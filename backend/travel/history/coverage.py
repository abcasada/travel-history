"""Daily coverage per user and source, for the tracking bake-off (work-order item 12, T10;
tracking.md §9.3, D-140).

For every local calendar day and every series (each point source, plus the groups `google` and
`tracking`) a `CoverageReport` row records: points, hours with at least one point, hours covered,
the empty hours and the longest gap. Rows are derived data: computing a day deletes its rows and
writes them again, so every run is idempotent.

**Which zone a day is in** (D-140): the zone of the user's confirmed home period covering the
day; else the zone near the first point of that UTC date; else the account's `time_zone`
preference; else UTC. Each row stores the zone, where it came from, the UTC start of the day and
its length (23 or 25 hours on a DST change). Hours are counted from the day's start, so an
hour index never repeats on the day the clocks go back.

**Hours covered** is what the bake-off compares: an hour counts when it has a point, or when it
lies inside a stationary stretch (two consecutive points of the series at most
`STATIONARY_GAP` apart in time and `STATIONARY_M` apart in space: the phone stayed put, so a
tracker in "significant changes" mode stays silent), or, for `google`, inside a current Timeline
segment (a visit or activity: Google knows where the user was without a point). Without these a
silent-but-stationary tracker and Google's point-free visits would both look like gaps.

Everything runs as the user (inside their RLS transaction, `travel_app`): the job and the
backfill command call `compute_days` once per user via `travel.core.jobs`.
"""

from __future__ import annotations

import bisect
import datetime as dt
import itertools
import math
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db import connection, transaction
from django.utils import timezone

from .models import CoverageReport, CoverageSource, HomePeriod, PointSource

GROUPS: dict[str, frozenset[str]] = {
    CoverageSource.GOOGLE: frozenset({PointSource.GOOGLE_RAW, PointSource.GOOGLE_PATH}),
    CoverageSource.TRACKING: frozenset(
        {PointSource.OWNTRACKS, PointSource.OVERLAND, PointSource.GPSLOGGER, PointSource.COLOTA}
    ),
}
STATIONARY_GAP = dt.timedelta(hours=12)
STATIONARY_M = 200.0
CHUNK_DAYS = 31  # days per points query (and per transaction in the backfill)
NIGHTLY_DAYS = 4  # the nightly job recomputes this many recent days (late uploads, far zones)
# Any local day starts at most 14 h before and ends at most 12 h after its UTC date.
ZONE_SLACK = dt.timedelta(hours=14)
HOUR = 3600
WRITE_LOCK = 0x54384356  # first key of the per-owner transaction lock around a day's rewrite


@dataclass(frozen=True)
class DayZone:
    zone: ZoneInfo
    source: str
    start: dt.datetime  # UTC
    end: dt.datetime  # UTC, exclusive

    @property
    def hours(self) -> int:
        return math.ceil((self.end - self.start).total_seconds() / HOUR)


def day_bounds(day: dt.date, zone: ZoneInfo) -> tuple[dt.datetime, dt.datetime]:
    """UTC start and end of a local calendar day. A midnight the clocks skip resolves to the
    first instant after it (zoneinfo maps a missing time with the offset before the change)."""
    start = dt.datetime.combine(day, dt.time(), tzinfo=zone).astimezone(dt.UTC)
    end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(), tzinfo=zone).astimezone(dt.UTC)
    return start, end


def _zone(name: str | None) -> ZoneInfo | None:
    if not name or not isinstance(name, str):
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


@dataclass
class _ZoneResolver:
    """Picks each day's zone for one user (D-140)."""

    homes: list[tuple[dt.date | None, dt.date | None, ZoneInfo]]
    account: ZoneInfo | None
    near_cache: dict[tuple[float, float], ZoneInfo | None] = field(default_factory=dict)

    @classmethod
    def for_user(cls, user_id: int) -> _ZoneResolver:
        from travel.accounts.models import DeviceClass, User, UserPreference

        person_id = User.objects.filter(pk=user_id).values_list("person_id", flat=True).first()
        homes = []
        if person_id is not None:
            periods = HomePeriod.objects.filter(
                person_id=person_id,
                kind=HomePeriod.Kind.HOME,
                status=HomePeriod.Status.CONFIRMED,
                point__isnull=False,
            )
            resolver = cls([], None)
            for period in periods:
                zone = resolver.near(period.point.y, period.point.x)
                if zone is not None:
                    homes.append((period.valid_from, period.valid_to, zone))
        pref = (
            UserPreference.objects.filter(
                user_id=user_id, key="time_zone", device_class=DeviceClass.ANY
            )
            .values_list("value", flat=True)
            .first()
        )
        return cls(homes, _zone(pref))

    def near(self, lat: float, lon: float) -> ZoneInfo | None:
        from travel.trips.sheet.resolve import nearest_zone

        key = (round(lat, 1), round(lon, 1))
        if key not in self.near_cache:
            found = nearest_zone(lat, lon)
            self.near_cache[key] = _zone(found[0]) if found else None
        return self.near_cache[key]

    def pick(self, day: dt.date, first_point: tuple[float, float] | None) -> tuple[ZoneInfo, str]:
        for start, end, zone in self.homes:
            if (start is None or start <= day) and (end is None or day <= end):
                return zone, CoverageReport.ZoneSource.HOME
        if first_point is not None:
            zone = self.near(first_point[1], first_point[0])
            if zone is not None:
                return zone, CoverageReport.ZoneSource.POINTS
        if self.account is not None:
            return self.account, CoverageReport.ZoneSource.ACCOUNT
        return ZoneInfo("UTC"), CoverageReport.ZoneSource.UTC


def _metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    lon1, lat1, lon2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 6_371_000.0 * 2 * math.asin(min(1.0, math.sqrt(h)))


@dataclass
class _Series:
    """One series' points in the fetched window (epoch seconds, sorted) and the intervals it
    is known to have stayed put (or, for Google, the current segments)."""

    times: list[float] = field(default_factory=list)
    coords: list[tuple[float, float]] = field(default_factory=list)
    known: list[tuple[float, float]] = field(default_factory=list)  # sorted by start
    longest: float = 0.0  # the longest known interval, to bound the search per day

    def add_stationary(self) -> None:
        limit = STATIONARY_GAP.total_seconds()
        for i in range(len(self.times) - 1):
            t0, t1 = self.times[i], self.times[i + 1]
            if t1 - t0 <= limit and _metres(self.coords[i], self.coords[i + 1]) <= STATIONARY_M:
                self.known.append((t0, t1))


def _mark(hours: set[int], start: float, end: float, day_start: float, n: int) -> None:
    """Add the hours of [day_start, + n h) that the interval [start, end] overlaps."""
    lo = max(start, day_start)
    hi = min(end, day_start + n * HOUR)
    if hi < lo:
        return
    first = int((lo - day_start) // HOUR)
    last = min(n - 1, math.ceil((hi - day_start) / HOUR) - 1) if hi > lo else first
    hours.update(range(first, max(first, last) + 1))


def _row(owner_id: int, day: dt.date, source: str, dz: DayZone, s: _Series) -> CoverageReport:
    start, end = dz.start.timestamp(), dz.end.timestamp()
    n = dz.hours
    lo = bisect.bisect_left(s.times, start)
    hi = bisect.bisect_left(s.times, end)
    inside = s.times[lo:hi]
    with_points = {int((t - start) // HOUR) for t in inside}
    covered = set(with_points)
    # Known intervals that can overlap the day start at most `longest` before it.
    k_lo = bisect.bisect_left(s.known, (start - s.longest, -math.inf))
    k_hi = bisect.bisect_left(s.known, (end, -math.inf))
    for k_start, k_end in s.known[k_lo:k_hi]:
        if k_end >= start:
            _mark(covered, k_start, k_end, start, n)
    edges = [start, *inside, end]
    gap = max(b - a for a, b in itertools.pairwise(edges))
    return CoverageReport(
        owner_id=owner_id,
        day=day,
        source=source,
        tz=dz.zone.key,
        tz_source=dz.source,
        day_start=dz.start,
        hours_in_day=n,
        points=len(inside),
        hours_with_points=len(with_points),
        hours_covered=len(covered),
        empty_hours=[h for h in range(n) if h not in with_points],
        longest_gap_s=int(gap),
    )


def _fetch(
    owner_id: int, start: dt.datetime, end: dt.datetime
) -> tuple[dict[str, _Series], list[tuple]]:
    """The owner's points in [start, end) by source, and current segments overlapping it. The
    explicit owner filter matters when a management command runs this as the owner role, which
    row-level security doesn't restrict; under `travel_app` RLS enforces the same."""
    by_source: dict[str, _Series] = defaultdict(_Series)
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT extract(epoch FROM ts)::float8, source, ST_X(geom), ST_Y(geom)
              FROM history_locationpoint
             WHERE owner_id = %s AND ts >= %s AND ts < %s
             ORDER BY ts
            """,
            [owner_id, start, end],
        )
        rows = cursor.fetchall()
        cursor.execute(
            """
            SELECT extract(epoch FROM start_utc)::float8, extract(epoch FROM end_utc)::float8
              FROM history_timelinesegment
             WHERE owner_id = %s AND is_current AND kind <> 'memory'
               AND end_utc >= %s AND start_utc < %s
             ORDER BY start_utc
            """,
            [owner_id, start, end],
        )
        segments = cursor.fetchall()
    for t, source, lon, lat in rows:
        series = by_source[source]
        series.times.append(t)
        series.coords.append((lon, lat))
        for group, members in GROUPS.items():
            if source in members:
                g = by_source[group]
                g.times.append(t)
                g.coords.append((lon, lat))
    return by_source, segments


def _first_points(rows_by_source: dict[str, _Series]) -> dict[dt.date, tuple[float, float]]:
    """The first point (lon, lat) of each UTC date, over every source."""
    first: dict[dt.date, tuple[float, float, float]] = {}
    for source, series in rows_by_source.items():
        if source in GROUPS:
            continue
        for t, coord in zip(series.times, series.coords, strict=True):
            day = dt.datetime.fromtimestamp(t, dt.UTC).date()
            if day not in first or t < first[day][0]:
                first[day] = (t, *coord)
    return {day: (lon, lat) for day, (_t, lon, lat) in first.items()}


def data_span(owner_id: int) -> tuple[dt.date, dt.date] | None:
    """The owner's first and last UTC date with points or current segments."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT least((SELECT min(ts) FROM history_locationpoint WHERE owner_id = %(o)s),
                         s.lo),
                   greatest((SELECT max(ts) FROM history_locationpoint WHERE owner_id = %(o)s),
                            s.hi)
              FROM (SELECT min(start_utc) AS lo, max(end_utc) AS hi
                      FROM history_timelinesegment
                     WHERE owner_id = %(o)s AND is_current AND kind <> 'memory') s
            """,
            {"o": owner_id},
        )
        lo, hi = cursor.fetchone()
    if lo is None:
        return None
    return lo.astimezone(dt.UTC).date(), hi.astimezone(dt.UTC).date()


@dataclass
class Result:
    days: int = 0  # days computed (complete days in the range)
    rows: int = 0


def compute_days(
    owner_id: int, first: dt.date, last: dt.date, *, now: dt.datetime | None = None
) -> Result:
    """Recompute the caller's coverage rows for local days [first, last]. Must run inside the
    owner's RLS transaction. Days that haven't ended yet in their zone are left alone; days
    outside the caller's data are not visited (no rows to write), so a long range is cheap."""
    now = now or timezone.now()
    result = Result()
    span = data_span(owner_id)
    if span is None:
        CoverageReport.objects.filter(owner_id=owner_id, day__range=(first, last)).delete()
        return result
    # A local day can hold points from the UTC date before or after it.
    lo = max(first, span[0] - dt.timedelta(days=1))
    hi = min(last, span[1] + dt.timedelta(days=1))
    if lo > hi:
        CoverageReport.objects.filter(owner_id=owner_id, day__range=(first, last)).delete()
        return result
    zones = _ZoneResolver.for_user(owner_id)
    day = lo
    while day <= hi:
        chunk_end = min(hi, day + dt.timedelta(days=CHUNK_DAYS - 1))
        _compute_chunk(owner_id, day, chunk_end, zones, now, result)
        day = chunk_end + dt.timedelta(days=1)
    # Days of the range outside the data: nothing there now.
    CoverageReport.objects.filter(owner_id=owner_id, day__range=(first, last)).exclude(
        day__range=(lo, hi)
    ).delete()
    return result


def _compute_chunk(
    owner_id: int,
    first: dt.date,
    last: dt.date,
    zones: _ZoneResolver,
    now: dt.datetime,
    result: Result,
) -> None:
    window_start = dt.datetime.combine(first, dt.time(), tzinfo=dt.UTC) - ZONE_SLACK
    window_end = dt.datetime.combine(last + dt.timedelta(days=1), dt.time(), tzinfo=dt.UTC)
    window_end += ZONE_SLACK
    # Points a little outside the window decide whether its edge hours were stationary.
    by_source, segments = _fetch(
        owner_id, window_start - STATIONARY_GAP, window_end + STATIONARY_GAP
    )
    for series in by_source.values():
        series.add_stationary()
    if segments:
        by_source[CoverageSource.GOOGLE].known.extend(segments)
    for series in by_source.values():
        series.known.sort()
        series.longest = max((b - a for a, b in series.known), default=0.0)
    first_points = _first_points(by_source)

    rows: list[CoverageReport] = []
    done: list[dt.date] = []
    day = first
    while day <= last:
        zone, zone_source = zones.pick(day, first_points.get(day))
        start, end = day_bounds(day, zone)
        if end <= now:
            dz = DayZone(zone, zone_source, start, end)
            done.append(day)
            for source, series in by_source.items():
                row = _row(owner_id, day, source, dz, series)
                if row.points or row.hours_covered:
                    rows.append(row)
        day += dt.timedelta(days=1)
    with transaction.atomic():
        # Writers of one owner's rows (nightly job, backfill, refresh after an import, the
        # page's Recompute) take turns, so two never insert the same day at once.
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [WRITE_LOCK, owner_id])
        CoverageReport.objects.filter(owner_id=owner_id, day__in=done).delete()
        CoverageReport.objects.bulk_create(rows)
    result.days += len(done)
    result.rows += len(rows)


def nightly(owner_id: int, *, now: dt.datetime | None = None) -> Result:
    """Job body (`coverage_reports`): recompute the last NIGHTLY_DAYS days that have ended,
    which covers yesterday everywhere plus late tracker uploads."""
    now = now or timezone.now()
    today = now.astimezone(dt.UTC).date()
    return compute_days(owner_id, today - dt.timedelta(days=NIGHTLY_DAYS), today, now=now)


def iter_chunks(first: dt.date, last: dt.date, days: int) -> Iterable[tuple[dt.date, dt.date]]:
    day = first
    while day <= last:
        end = min(last, day + dt.timedelta(days=days - 1))
        yield day, end
        day = end + dt.timedelta(days=1)


# --- The bake-off comparison (tracking.md §9.3) ---------------------------------------------

BAKEOFF_SHARE = 0.95  # self-hosted ≥ Google on at least this share of days …
BAKEOFF_MIN_DAYS = 28  # … over at least four weeks of parallel running


@dataclass(frozen=True)
class Summary:
    first_tracking_day: dt.date | None
    days_compared: int
    days_tracking_ok: int  # self-hosted covered at least as many hours as Google
    share: float | None
    meets_rule: bool


def summarize(rows: Iterable[CoverageReport]) -> Summary:
    """The coverage half of the bake-off rule: from the first day with self-hosted data in the
    rows, every day on which either group has data counts; a day passes when `tracking` covers
    at least as many hours as `google` (a day the tracker missed entirely counts as a failure).
    The trip half (no trip missed) waits for trip detection (work-order item 22)."""
    by_day: dict[dt.date, dict[str, int]] = defaultdict(dict)
    for row in rows:
        if row.source in GROUPS:
            by_day[row.day][row.source] = row.hours_covered
    tracking_days = [d for d, g in by_day.items() if CoverageSource.TRACKING in g]
    if not tracking_days:
        return Summary(None, 0, 0, None, False)
    start = min(tracking_days)
    compared = [g for d, g in by_day.items() if d >= start]
    ok = sum(
        1 for g in compared if g.get(CoverageSource.TRACKING, 0) >= g.get(CoverageSource.GOOGLE, 0)
    )
    share = ok / len(compared)
    return Summary(
        first_tracking_day=start,
        days_compared=len(compared),
        days_tracking_ok=ok,
        share=share,
        meets_rule=len(compared) >= BAKEOFF_MIN_DAYS and share >= BAKEOFF_SHARE,
    )


def refresh_range(owner_id: int, first: dt.date | None, last: dt.date | None) -> Result:
    """Recompute [first, last] (an open end: the edge of the owner's data), a chunk per
    transaction; after a change to the owner's confirmed home periods moves days' zones
    (item 15, D-160). Runs as the owner."""
    from travel.core.rls import rls_context

    with rls_context(owner_id):
        span = data_span(owner_id)
    result = Result()
    if span is None:
        return result
    first = max(first or span[0], span[0] - dt.timedelta(days=1))
    last = min(last or span[1], span[1] + dt.timedelta(days=1))
    for chunk_first, chunk_last in iter_chunks(first, last, CHUNK_DAYS):
        with rls_context(owner_id):
            part = compute_days(owner_id, chunk_first, chunk_last)
        result.days += part.days
        result.rows += part.rows
    return result


def refresh_after_import(owner_id: int, batch_id: int) -> Result:
    """Recompute the days an import touched (timeline-import.md §8 step 6): from its first to
    its last point or segment, a chunk per transaction. Runs as the owner."""
    from travel.core.rls import rls_context

    with rls_context(owner_id), connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT least(p.lo, s.lo), greatest(p.hi, s.hi)
              FROM (SELECT min(ts) AS lo, max(ts) AS hi FROM history_locationpoint
                     WHERE owner_id = %(o)s AND import_batch_id = %(b)s) p,
                   (SELECT min(start_utc) AS lo, max(end_utc) AS hi
                      FROM history_timelinesegment
                     WHERE owner_id = %(o)s AND import_batch_id = %(b)s) s
            """,
            {"o": owner_id, "b": batch_id},
        )
        lo, hi = cursor.fetchone()
    result = Result()
    if lo is None:
        return result
    first = lo.astimezone(dt.UTC).date() - dt.timedelta(days=1)
    last = hi.astimezone(dt.UTC).date() + dt.timedelta(days=1)
    for chunk_first, chunk_last in iter_chunks(first, last, CHUNK_DAYS):
        with rls_context(owner_id):
            part = compute_days(owner_id, chunk_first, chunk_last)
        result.days += part.days
        result.rows += part.rows
    return result
