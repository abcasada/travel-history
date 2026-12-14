"""Home-period suggestions from raw history: the "dominant sleeping location" (home-history.md
§10.1; work-order item 15, T9; D-160).

1. **Nights.** Night *n* is the window 01:00-05:00 local on the morning after date *n* (so a
   home "on night n" is where the person slept after the evening of date n, and a period's
   dates are the nights spent there). The zone is that of the history sample nearest the night,
   looked up in the gazetteer (the nearest GeoNames place's zone), else the visit's recorded UTC
   offset, else the solar offset of its longitude. Windows are computed from local wall times,
   so they are 3 or 5 hours long on the nights the clocks change.
2. **Night location.** What the history says about the window: current Timeline visits (their
   overlap with the window, at the visit's point) take priority; the rest of the window is
   filled from points (accuracy ≤ `MAX_ACCURACY_M`): between two consecutive points at most
   `EPS_M` apart and at most `STATIONARY_GAP` apart in time the person stayed put at the first
   one; two farther apart but close in time (`MOVING_GAP`) split the interval between them;
   anything else is unknown. The located time is clustered (greedy, `EPS_M` around the
   longest-dwelling pieces first); the night's location is the cluster with the most time if it
   covers at least `NIGHT_SHARE` of the window, otherwise the night is unknown. This replaces
   §10.1's `ST_ClusterDBSCAN(minpoints = 3)`: the night is a handful of pieces, the dwell-time
   weighting does what minpoints did (a lone fix with nothing near it after it locates nothing),
   and DBSCAN's chaining along a slow walk is not wanted here (D-160).
3. **Sites.** Night locations within `EPS_M` of a site's first night snap to it.
4. **Candidate home** for night *i*: the site that is the location on at least `HOME_SHARE` of the
   known nights among the last `WINDOW_NIGHTS` (at least `MIN_KNOWN` of them known). A site near
   a Google home label (a `HOME`/`INFERRED_HOME` visit or place hint) needs only
   `HINT_SHARE`: a boost, never decisive.
5. **Runs.** Consecutive nights with the same candidate (unknown nights between them bridged)
   form a run; a run counts when the person actually slept at its site over at least
   `MIN_HOLD_NIGHTS` nights (first to last). A counted run between two runs of one other site
   is a **long stay**; the rest are homes, merged across long stays. A move's boundary lies
   between the last night at the old site and the first at the new one: the new home starts on
   its first night, the old one ends the day before; precision `day` when those nights are
   adjacent, else `approximate` with the gap in `evidence`. The first home starts with the data
   (`approximate`); a home still held at the end of the data is open-ended.

`suggest(owner_id)` computes suggestions; `run(owner_id)` writes them (see `write_suggestions`
for what it never touches). Everything runs as the owner, inside their RLS transaction.
Nothing here logs a location, a date or a count tied to a place.
"""

from __future__ import annotations

import bisect
import datetime as dt
import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db import connection

EPS_M = 150.0
NIGHT_START = dt.time(1)
NIGHT_END = dt.time(5)
NIGHT_SHARE = 0.5
MAX_ACCURACY_M = 250.0
STATIONARY_GAP = 12 * 3600.0  # seconds
MOVING_GAP = 30 * 60.0
WINDOW_NIGHTS = 28
MIN_KNOWN = 7
HOME_SHARE = 0.6
HINT_SHARE = 0.5
MIN_HOLD_NIGHTS = 21
OPEN_END_NIGHTS = 28  # a home held within this many nights of the data's end is open-ended
CHUNK_NIGHTS = 120  # nights per points query
ZONE_KM = 100.0
HOME_TYPES = frozenset({"HOME", "INFERRED_HOME"})
ALGORITHM = "night-v1"

PARAMS = {
    "algorithm": ALGORITHM,
    "eps_m": EPS_M,
    "night": [NIGHT_START.isoformat("minutes"), NIGHT_END.isoformat("minutes")],
    "night_share": NIGHT_SHARE,
    "window_nights": WINDOW_NIGHTS,
    "home_share": HOME_SHARE,
    "hint_share": HINT_SHARE,
    "min_known": MIN_KNOWN,
    "min_hold_nights": MIN_HOLD_NIGHTS,
}


def metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle distance between (lon, lat) pairs."""
    lon1, lat1, lon2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 6_371_000.0 * 2 * math.asin(min(1.0, math.sqrt(h)))


# --- Input -----------------------------------------------------------------------------------


@dataclass
class Visit:
    start: float  # epoch seconds
    end: float
    lon: float
    lat: float
    home_hint: bool = False
    offset_min: int | None = None


@dataclass
class History:
    """One owner's samples for a span of nights, sorted by time."""

    times: list[float] = field(default_factory=list)
    coords: list[tuple[float, float]] = field(default_factory=list)
    visits: list[Visit] = field(default_factory=list)
    visit_starts: list[float] = field(default_factory=list)
    longest_visit: float = 0.0

    def index_visits(self) -> None:
        self.visits.sort(key=lambda v: v.start)
        self.visit_starts = [v.start for v in self.visits]
        self.longest_visit = max((v.end - v.start for v in self.visits), default=0.0)

    def visits_between(self, lo: float, hi: float) -> list[Visit]:
        first = bisect.bisect_left(self.visit_starts, lo - self.longest_visit)
        last = bisect.bisect_left(self.visit_starts, hi)
        return [v for v in self.visits[first:last] if v.end > lo]

    def nearest_sample(
        self, when: float, within: float
    ) -> tuple[tuple[float, float], int | None] | None:
        """The location (and a visit's UTC offset) of the sample nearest `when`."""
        best: tuple[float, tuple[float, float], int | None] | None = None
        for v in self.visits_between(when - within, when + within):
            gap = 0.0 if v.start <= when <= v.end else min(abs(v.start - when), abs(v.end - when))
            if best is None or gap < best[0]:
                best = (gap, (v.lon, v.lat), v.offset_min)
        i = bisect.bisect_left(self.times, when)
        for j in (i - 1, i):
            if 0 <= j < len(self.times):
                gap = abs(self.times[j] - when)
                if gap <= within and (best is None or gap < best[0]):
                    best = (gap, self.coords[j], None)
        return None if best is None else (best[1], best[2])


def data_span(owner_id: int) -> tuple[dt.datetime, dt.datetime] | None:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT least((SELECT min(ts) FROM history_locationpoint WHERE owner_id = %(o)s),
                         (SELECT min(start_utc) FROM history_timelinesegment
                           WHERE owner_id = %(o)s AND is_current AND kind = 'visit')),
                   greatest((SELECT max(ts) FROM history_locationpoint WHERE owner_id = %(o)s),
                            (SELECT max(end_utc) FROM history_timelinesegment
                              WHERE owner_id = %(o)s AND is_current AND kind = 'visit'))
            """,
            {"o": owner_id},
        )
        lo, hi = cursor.fetchone()
    if lo is None:
        return None
    return lo, hi


def fetch(owner_id: int, start: dt.datetime, end: dt.datetime) -> History:
    """The owner's usable points and current visits in [start, end). The explicit owner filter
    matters when this runs as the owner role (management command); under `travel_app` row-level
    security enforces the same."""
    history = History()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT extract(epoch FROM ts)::float8, ST_X(geom), ST_Y(geom)
              FROM history_locationpoint
             WHERE owner_id = %s AND ts >= %s AND ts < %s
               AND (accuracy_m IS NULL OR accuracy_m <= %s)
             ORDER BY ts
            """,
            [owner_id, start, end, MAX_ACCURACY_M],
        )
        for t, lon, lat in cursor.fetchall():
            history.times.append(t)
            history.coords.append((lon, lat))
        cursor.execute(
            """
            SELECT extract(epoch FROM start_utc)::float8, extract(epoch FROM end_utc)::float8,
                   ST_X(ST_PointOnSurface(geom)), ST_Y(ST_PointOnSurface(geom)),
                   semantic_type, utc_offset_min
              FROM history_timelinesegment
             WHERE owner_id = %s AND is_current AND kind = 'visit' AND geom IS NOT NULL
               AND end_utc >= %s AND start_utc < %s
            """,
            [owner_id, start, end],
        )
        for s, e, lon, lat, semantic, offset in cursor.fetchall():
            history.visits.append(
                Visit(s, e, lon, lat, (semantic or "").upper() in HOME_TYPES, offset)
            )
    history.index_visits()
    return history


def home_hints(owner_id: int) -> list[tuple[float, float]]:
    """Google's home labels (place hints), as (lon, lat)."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT ST_X(point), ST_Y(point) FROM history_placehint"
            " WHERE owner_id = %s AND label = 'HOME'",
            [owner_id],
        )
        return [tuple(row) for row in cursor.fetchall()]


# --- Zones -------------------------------------------------------------------------------------


class ZoneFinder:
    """The zone at a location: the nearest gazetteer place's (within `ZONE_KM`), cached per
    0.1° cell; None where nothing is near (open sea, an empty gazetteer)."""

    def __init__(self) -> None:
        self.cache: dict[tuple[float, float], ZoneInfo | None] = {}

    def __call__(self, lon: float, lat: float) -> ZoneInfo | None:
        key = (round(lon, 1), round(lat, 1))
        if key not in self.cache:
            self.cache[key] = self._lookup(lon, lat)
        return self.cache[key]

    @staticmethod
    def _lookup(lon: float, lat: float) -> ZoneInfo | None:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT timezone, ST_DistanceSphere(point, ST_SetSRID(ST_MakePoint(%s, %s), 4326))
                  FROM geo_geonamesplace
                 WHERE timezone <> ''
                 ORDER BY point <-> ST_SetSRID(ST_MakePoint(%s, %s), 4326)
                 LIMIT 1
                """,
                [lon, lat, lon, lat],
            )
            row = cursor.fetchone()
        if row is None or row[1] > ZONE_KM * 1000:
            return None
        try:
            return ZoneInfo(row[0])
        except (ZoneInfoNotFoundError, ValueError):
            return None


def fixed_zone(minutes: int) -> dt.tzinfo:
    return dt.timezone(dt.timedelta(minutes=minutes))


def solar_zone(lon: float) -> dt.tzinfo:
    return fixed_zone(round(lon / 15.0) * 60)


def night_window(night: dt.date, zone: dt.tzinfo) -> tuple[float, float]:
    """UTC epoch bounds of night `night` (01:00-05:00 local on the next morning)."""
    morning = night + dt.timedelta(days=1)
    start = dt.datetime.combine(morning, NIGHT_START, tzinfo=zone).astimezone(dt.UTC)
    end = dt.datetime.combine(morning, NIGHT_END, tzinfo=zone).astimezone(dt.UTC)
    return start.timestamp(), end.timestamp()


# --- One night -----------------------------------------------------------------------------


@dataclass(frozen=True)
class NightLocation:
    night: dt.date
    lon: float
    lat: float
    share: float  # of the window
    home_hint: bool


def _uncovered(lo: float, hi: float, covered: list[tuple[float, float]]) -> float:
    """Length of [lo, hi] outside the (sorted, disjoint) covered intervals."""
    length = hi - lo
    for c_lo, c_hi in covered:
        overlap = min(hi, c_hi) - max(lo, c_lo)
        if overlap > 0:
            length -= overlap
    return max(0.0, length)


def locate_night(history: History, night: dt.date, ws: float, we: float) -> NightLocation | None:
    """Where the person slept on `night`, given the window's UTC bounds (step 2)."""
    window = we - ws
    if window <= 0:
        return None
    pieces: list[tuple[float, tuple[float, float], bool]] = []  # (seconds, (lon, lat), hint)
    covered: list[tuple[float, float]] = []
    for v in history.visits_between(ws, we):
        lo, hi = max(ws, v.start), min(we, v.end)
        if hi > lo:
            pieces.append((hi - lo, (v.lon, v.lat), v.home_hint))
            covered.append((lo, hi))
    covered.sort()
    merged: list[tuple[float, float]] = []
    for lo, hi in covered:
        if merged and lo <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
        else:
            merged.append((lo, hi))
    times, coords = history.times, history.coords
    first = max(0, bisect.bisect_left(times, ws) - 1)
    last = bisect.bisect_right(times, we)
    for i in range(first, min(last, len(times) - 1)):
        t0, t1 = times[i], times[i + 1]
        if t1 <= ws or t0 >= we:
            continue
        gap = t1 - t0
        a, b = coords[i], coords[i + 1]
        if gap <= STATIONARY_GAP and metres(a, b) <= EPS_M:
            spans = [(t0, t1, a)]
        elif gap <= MOVING_GAP:
            mid = (t0 + t1) / 2
            spans = [(t0, mid, a), (mid, t1, b)]
        else:
            continue
        for lo, hi, where in spans:
            lo, hi = max(ws, lo), min(we, hi)
            if hi > lo:
                seconds = _uncovered(lo, hi, merged)
                if seconds > 0:
                    pieces.append((seconds, where, False))
    if not pieces:
        return None
    pieces.sort(key=lambda p: -p[0])
    clusters: list[list] = []  # [seed, seconds, sum_lon·s, sum_lat·s, hint]
    for seconds, where, hint in pieces:
        for cluster in clusters:
            if metres(cluster[0], where) <= EPS_M:
                cluster[1] += seconds
                cluster[2] += where[0] * seconds
                cluster[3] += where[1] * seconds
                cluster[4] = cluster[4] or hint
                break
        else:
            clusters.append([where, seconds, where[0] * seconds, where[1] * seconds, hint])
    best = max(clusters, key=lambda c: c[1])
    share = best[1] / window
    if share < NIGHT_SHARE:
        return None
    return NightLocation(night, best[2] / best[1], best[3] / best[1], min(1.0, share), best[4])


def locate_nights(owner_id: int, first: dt.date, last: dt.date) -> list[NightLocation]:
    """Night locations of the owner for nights [first, last], a chunk of nights per query."""
    zones = ZoneFinder()
    found: list[NightLocation] = []
    zone: dt.tzinfo | None = None
    night = first
    while night <= last:
        chunk_last = min(last, night + dt.timedelta(days=CHUNK_NIGHTS - 1))
        start = dt.datetime.combine(night, dt.time(), tzinfo=dt.UTC) - dt.timedelta(days=1)
        end = dt.datetime.combine(chunk_last, dt.time(), tzinfo=dt.UTC) + dt.timedelta(days=3)
        history = fetch(owner_id, start, end)
        while night <= chunk_last:
            if zone is None:
                # The first guess: the solar zone of the chunk's first sample.
                where = history.coords[0] if history.coords else None
                if where is None and history.visits:
                    where = (history.visits[0].lon, history.visits[0].lat)
                zone = solar_zone(where[0]) if where else dt.UTC
            ws, we = night_window(night, zone)
            near = history.nearest_sample((ws + we) / 2, 6 * 3600.0)
            if near is not None:
                where, offset = near
                zone = zones(*where) or (
                    fixed_zone(offset) if offset is not None else solar_zone(where[0])
                )
                ws, we = night_window(night, zone)
                located = locate_night(history, night, ws, we)
                if located is not None:
                    found.append(located)
            night += dt.timedelta(days=1)
    return found


# --- Sites, candidates, runs ---------------------------------------------------------------


@dataclass
class Site:
    seed: tuple[float, float]
    nights: int = 0
    sum_lon: float = 0.0
    sum_lat: float = 0.0
    hint: bool = False

    @property
    def point(self) -> tuple[float, float]:
        return (self.sum_lon / self.nights, self.sum_lat / self.nights)


def snap_sites(
    nights: list[NightLocation], hints: Sequence[tuple[float, float]] = ()
) -> tuple[list[Site], list[int]]:
    """Step 3: a site id per night location (in order), and the sites."""
    sites: list[Site] = []
    grid: dict[tuple[int, int], list[int]] = {}
    cell = EPS_M / 111_000.0  # degrees of latitude; longitude cells are no narrower

    def key(lon: float, lat: float) -> tuple[int, int]:
        return (math.floor(lon / cell), math.floor(lat / cell))

    ids: list[int] = []
    for n in nights:
        where = (n.lon, n.lat)
        kx, ky = key(*where)
        # A longitude degree is shorter than a latitude degree, so look a few cells across.
        span = max(1, math.ceil(1 / max(0.05, math.cos(math.radians(n.lat)))))
        found = None
        best = EPS_M
        for dx in range(-span, span + 1):
            for dy in (-1, 0, 1):
                for sid in grid.get((kx + dx, ky + dy), ()):
                    d = metres(sites[sid].seed, where)
                    if d <= best:
                        found, best = sid, d
        if found is None:
            found = len(sites)
            sites.append(Site(where))
            grid.setdefault((kx, ky), []).append(found)
        site = sites[found]
        site.nights += 1
        site.sum_lon += n.lon
        site.sum_lat += n.lat
        site.hint = site.hint or n.home_hint
        ids.append(found)
    for site in sites:
        if any(metres(site.point, h) <= EPS_M for h in hints):
            site.hint = True
    return sites, ids


def candidates(days: list[int | None], sites: list[Site]) -> list[int | None]:
    """Step 4: the candidate home site per night (None when no site dominates)."""
    counts: Counter[int] = Counter()
    known = 0
    out: list[int | None] = []
    for i, site in enumerate(days):
        if site is not None:
            counts[site] += 1
            known += 1
        if i >= WINDOW_NIGHTS:
            old = days[i - WINDOW_NIGHTS]
            if old is not None:
                counts[old] -= 1
                known -= 1
                if counts[old] == 0:
                    del counts[old]
        best = None
        if known >= MIN_KNOWN:
            for sid, n in counts.items():
                need = (HINT_SHARE if sites[sid].hint else HOME_SHARE) * known
                if n >= need and (best is None or n > counts[best]):
                    best = sid
        out.append(best)
    return out


@dataclass
class Run:
    site: int
    first: int  # night index of the first night actually at the site
    last: int
    kind: str = "home"


def runs(days: list[int | None], cands: list[int | None]) -> list[Run]:
    """Step 5: runs of one candidate that held for at least MIN_HOLD_NIGHTS nights."""
    raw: list[tuple[int, int, int]] = []  # (site, first candidate index, last)
    for i, c in enumerate(cands):
        if c is None:
            continue
        if raw and raw[-1][0] == c:
            raw[-1] = (c, raw[-1][1], i)
        else:
            raw.append((c, i, i))
    held: list[Run] = []
    for site, a, b in raw:
        lo = max(0, a - WINDOW_NIGHTS + 1)
        at = [j for j in range(lo, b + 1) if days[j] == site]
        if at and at[-1] - at[0] + 1 >= MIN_HOLD_NIGHTS:
            if held and held[-1].site == site:
                held[-1].last = max(held[-1].last, at[-1])
            else:
                held.append(Run(site, at[0], at[-1]))
    # A run between two runs of one other site is a long stay; the home holds across it.
    homes: list[Run] = []
    stays: list[Run] = []
    for k, run in enumerate(held):
        before = held[k - 1] if k > 0 else None
        after = held[k + 1] if k + 1 < len(held) else None
        if before and after and before.site == after.site != run.site:
            run.kind = "long_stay"
            stays.append(run)
            continue
        if homes and homes[-1].site == run.site:
            homes[-1].last = max(homes[-1].last, run.last)
        else:
            homes.append(run)
    return sorted(homes + stays, key=lambda r: (r.first, r.kind))


# --- Suggestions ---------------------------------------------------------------------------


@dataclass
class Suggestion:
    kind: str
    lon: float
    lat: float
    valid_from: dt.date | None
    valid_to: dt.date | None
    from_precision: str
    to_precision: str
    evidence: dict


def suggest(owner_id: int) -> tuple[list[Suggestion], dict]:
    """Suggested home periods and long stays for the owner, and a summary (counts only)."""
    span = data_span(owner_id)
    summary = {"nights": 0, "known_nights": 0, "sites": 0, "homes": 0, "long_stays": 0}
    if span is None:
        return [], summary
    # Night n's window lies on date n + 1 somewhere between UTC-12 and UTC+14.
    first = span[0].astimezone(dt.UTC).date() - dt.timedelta(days=2)
    last = span[1].astimezone(dt.UTC).date()
    located = locate_nights(owner_id, first, last)
    return from_nights(located, first, last, home_hints(owner_id), summary)


def from_nights(
    located: list[NightLocation],
    first: dt.date,
    last: dt.date,
    hints: Sequence[tuple[float, float]] = (),
    summary: dict | None = None,
) -> tuple[list[Suggestion], dict]:
    """Steps 3-5 on night locations (separate from the database for tests)."""
    summary = summary if summary is not None else {}
    total = (last - first).days + 1
    summary.update(nights=total, known_nights=len(located))
    if not located:
        summary.update(sites=0, homes=0, long_stays=0)
        return [], summary
    sites, ids = snap_sites(located, hints)
    days: list[int | None] = [None] * total
    for n, sid in zip(located, ids, strict=True):
        days[(n.night - first).days] = sid
    found = runs(days, candidates(days, sites))
    summary.update(
        sites=len(sites),
        homes=sum(r.kind == "home" for r in found),
        long_stays=sum(r.kind == "long_stay" for r in found),
    )

    def date(i: int) -> dt.date:
        return first + dt.timedelta(days=i)

    known_last = max(i for i, s in enumerate(days) if s is not None)
    homes = [r for r in found if r.kind == "home"]

    def boundary(before: Run, after: Run) -> tuple[int, int]:
        """The last night at the earlier home and the first night at the later one after it."""
        first_after = next(
            (j for j in range(before.last + 1, after.last + 1) if days[j] == after.site),
            after.first,
        )
        return before.last, first_after

    out: list[Suggestion] = []
    for run in found:
        site = sites[run.site]
        nights_at = sum(1 for j in range(run.first, run.last + 1) if days[j] == run.site)
        known = sum(1 for j in range(run.first, run.last + 1) if days[j] is not None)
        evidence: dict = {
            "algorithm": ALGORITHM,
            "first_night": date(run.first).isoformat(),
            "last_night": date(run.last).isoformat(),
            "nights_here": nights_at,
            "known_nights": known,
            "share": round(nights_at / known, 3) if known else 0.0,
            "google_home_hint": site.hint,
        }
        lon, lat = site.point
        if run.kind == "long_stay":
            out.append(
                Suggestion(
                    "long_stay", lon, lat, date(run.first), date(run.last), "day", "day", evidence
                )
            )
            continue
        k = next(i for i, h in enumerate(homes) if h is run)
        if k == 0:
            valid_from, from_precision = date(run.first), "approximate"
            evidence["starts_with_data"] = True
        else:
            last_before, first_here = boundary(homes[k - 1], run)
            valid_from = date(first_here)
            from_precision = "day" if first_here - last_before == 1 else "approximate"
            if first_here - last_before > 1:
                evidence["move_gap"] = {
                    "last_night_before": date(last_before).isoformat(),
                    "first_night_here": date(first_here).isoformat(),
                }
        if k + 1 < len(homes):
            last_here, first_next = boundary(run, homes[k + 1])
            valid_to = date(first_next - 1)
            to_precision = "day" if first_next - last_here == 1 else "approximate"
        elif known_last - run.last <= OPEN_END_NIGHTS:
            valid_to, to_precision = None, "approximate"
            evidence["open_ended"] = True
        else:
            valid_to, to_precision = date(run.last), "approximate"
        out.append(
            Suggestion(
                "home", lon, lat, valid_from, valid_to, from_precision, to_precision, evidence
            )
        )
    return out, summary
