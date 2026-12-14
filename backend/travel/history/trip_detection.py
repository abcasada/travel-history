"""Trip auto-detection from raw history (trip-detection.md §11; work-order item 18, T20; D-200).

What this module decides (it reads; `travel.trips.detected` writes):

1. **Home reference.** The owner's own person's *confirmed* home periods and long stays (a long
   stay counts as home while it lasts, §11 step 1). Period *p* (nights `valid_from` ..
   `valid_to`, home-history.md §10.3) is a reference from 00:00 local on `valid_from` to 00:00
   local two days after `valid_to`, so on a move day both homes count and an arrival at the new
   home in the morning is a return. Stretches without a confirmed period are skipped: detection
   never guesses a home.
2. **Excursions.** Samples (points with accuracy ≤ 250 m, Timeline visit and activity ends) in
   time order are *home* within the home radius of an active reference, else *away*. An
   excursion starts at the last home sample before an away one (at most `DEPART_MAX` before
   the first away sample) and ends at the first sample of a **return**: a run of home samples
   spanning at least the stay-point time, or followed by that long without an away sample.
   Driving past home doesn't end a trip. A silence longer than `MAX_GAP` ends it as well (its
   end is then unknown); an excursion that begins after such a silence has an unknown start.
3. **Nights** (§11 step 2). A night window (01:00-05:00 local by default) inside an excursion is
   located as home-history.md §10.3 locates nights (`home_detection.locate_night`). Located away
   from home: an away night. Unlocated: an away night when the last sample before the window
   and the first after it are both at least the day-trip distance from home (nobody drives that
   far home and back overnight), else unknown. Located at home (sparse data that missed the
   return): the excursion is cut there.
4. **Trips.** An excursion with an away night is an overnight trip from its start to its end
   (consecutive away nights merge because nothing in between was a return). Otherwise it is cut
   at its unknown nights and each part is a **day trip** if it reached the day-trip distance
   from home and lasted the day-trip duration (§11 step 3). Everything else stays raw history.
5. **Pieces** (§11 step 5). Inside a trip, current Timeline segments (nesting level 0) give
   stays (visits of at least the stay-point time) and moves (activities, the mode from the
   activity type, else from the speed). FLYING segments already linked to a flight leg
   (`travel.flights.dedupe.linked_segment_ids`) are skipped; their time stays covered so the
   flight's points aren't guessed again. Uncovered stretches use the points: stay-point
   detection (radius / time), then a speed-based mode for the moves between stays (median over
   2 minutes: walk < 2.5 m/s ≤ drive ≤ 55 m/s < flight, and a jump of more than 100 km is a
   flight). Moves shorter than the minimum mode time are absorbed into the move before (or
   after) them.
6. **Legs** split at mode changes and at stays of 2 hours or more (§11 step 6); shorter stays
   inside a leg become stops attached to it. Each stay becomes a stop (lodging when it holds
   a night window's middle). Flight legs get the nearest airports within 30 km of their ends;
   `travel.flights.matching` matches them to flight records.
7. **Fingerprint** (§11 step 8): sha256 of the owner and the start and end rounded to the hour.

Nothing here logs a location or a date, and nothing leaves the server (rule 13).
"""

from __future__ import annotations

import bisect
import datetime as dt
import hashlib
import itertools
import json
import math
import statistics
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from django.db import connection

from . import home_detection as nights_mod
from .home_detection import History, Visit, ZoneFinder, metres, solar_zone

ALGORITHM = "trips-v2"  # v2 (D-250): detections overlapping a hand-made trip are offered on it
PREFERENCE_KEY = "trip_detection"

# Fixed rules (not preferences): see the module docstring.
DEPART_MAX = 30 * 60.0  # seconds
MAX_GAP = 72 * 3600.0
LEG_SPLIT_STAY = 2 * 3600.0
MAX_ACCURACY_M = nights_mod.MAX_ACCURACY_M
WALK_MAX_MPS = 2.5
DRIVE_MAX_MPS = 55.0
JUMP_M = 100_000.0
SPEED_WINDOW = 120.0  # seconds: the median speed's window
AIRPORT_RADIUS_M = 30_000.0
GAP_MIN = 5 * 60.0  # an uncovered stretch shorter than this isn't analysed from points
CHUNK_DAYS = 60
MAX_ROUTE_POINTS = 10_000

# Google activity types -> leg modes (anything else: from the speed).
ACTIVITY_MODES = {
    "IN_PASSENGER_VEHICLE": "drive",
    "IN_VEHICLE": "drive",
    "IN_CAR": "drive",
    "DRIVING": "drive",
    "IN_TAXI": "drive",
    "MOTORCYCLING": "drive",
    "IN_BUS": "bus",
    "IN_TRAIN": "train",
    "IN_SUBWAY": "train",
    "IN_TRAM": "train",
    "IN_RAIL_VEHICLE": "train",
    "FLYING": "flight",
    "IN_FERRY": "boat",
    "SAILING": "boat",
    "BOATING": "boat",
    "WALKING": "walk",
    "RUNNING": "walk",
    "ON_FOOT": "walk",
    "HIKING": "walk",
    "CYCLING": "other",
    "ON_BICYCLE": "other",
    "SKIING": "other",
}


# --- Settings (per-user preferences, §11's table) ---------------------------------------------


@dataclass(frozen=True)
class Settings:
    home_radius_m: float = 805.0
    day_trip_min_km: float = 80.5
    day_trip_min_hours: float = 3.0
    night_start: dt.time = dt.time(1)
    night_end: dt.time = dt.time(5)
    stay_radius_m: float = 200.0
    stay_min_minutes: float = 20.0
    min_mode_minutes: float = 3.0

    def as_dict(self) -> dict:
        return {
            "home_radius_m": self.home_radius_m,
            "day_trip_min_km": self.day_trip_min_km,
            "day_trip_min_hours": self.day_trip_min_hours,
            "night_start": self.night_start.isoformat("minutes"),
            "night_end": self.night_end.isoformat("minutes"),
            "stay_radius_m": self.stay_radius_m,
            "stay_min_minutes": self.stay_min_minutes,
            "min_mode_minutes": self.min_mode_minutes,
        }


# Accepted range of each numeric preference; a value outside it (or of the wrong type) is
# ignored and the default used.
BOUNDS = {
    "home_radius_m": (100.0, 10_000.0),
    "day_trip_min_km": (10.0, 2_000.0),
    "day_trip_min_hours": (0.5, 24.0),
    "stay_radius_m": (25.0, 2_000.0),
    "stay_min_minutes": (5.0, 240.0),
    "min_mode_minutes": (0.5, 60.0),
}


LABELS = {
    "home_radius_m": "home radius",
    "day_trip_min_km": "day-trip minimum distance",
    "day_trip_min_hours": "day-trip minimum duration",
    "night_start": "night window start",
    "night_end": "night window end",
    "stay_radius_m": "stay radius",
    "stay_min_minutes": "stay minimum time",
    "min_mode_minutes": "minimum mode time",
}


def validate_settings(value: dict) -> tuple[Settings, dict[str, str]]:
    """Strict check of settings sent from the settings form (D-250): every known key must be
    a number in its range (or an HH:MM time, the night's start before its end); unknown keys
    are errors too. Returns the settings with defaults for missing keys and the errors by key
    (empty when valid). `parse_settings` stays lenient for what is already stored."""
    errors: dict[str, str] = {}
    for key in value:
        if key not in LABELS:
            errors[key] = "unknown setting"
    for name, (lo, hi) in BOUNDS.items():
        if name not in value:
            continue
        raw = value[name]
        if not isinstance(raw, int | float) or isinstance(raw, bool) or not math.isfinite(raw):
            errors[name] = f"{LABELS[name]} must be a number"
        elif not lo <= raw <= hi:
            errors[name] = f"{LABELS[name]} must be between {lo:g} and {hi:g}"
    times: dict[str, dt.time] = {}
    for name in ("night_start", "night_end"):
        if name not in value:
            continue
        raw = value[name]
        try:
            if not isinstance(raw, str) or len(raw) != 5:
                raise ValueError
            times[name] = dt.time.fromisoformat(raw)
        except ValueError:
            errors[name] = f"{LABELS[name]} must be a time like 01:00"
    start = times.get("night_start", Settings.night_start)
    end = times.get("night_end", Settings.night_end)
    if not ({"night_start", "night_end"} & errors.keys()) and not start < end:
        errors["night_end"] = "the night window must end after it starts (and not cross midnight)"
    if errors:
        return Settings(), errors
    return parse_settings(value), {}


def parse_settings(value: object) -> Settings:
    """Settings from the `trip_detection` preference: unknown keys and invalid values are
    ignored (the default stays)."""
    if not isinstance(value, dict):
        return Settings()
    kwargs: dict = {}
    for name, (lo, hi) in BOUNDS.items():
        raw = value.get(name)
        if isinstance(raw, int | float) and not isinstance(raw, bool) and lo <= raw <= hi:
            kwargs[name] = float(raw)
    times = {}
    for name in ("night_start", "night_end"):
        raw = value.get(name)
        if isinstance(raw, str):
            try:
                times[name] = dt.time.fromisoformat(raw)
            except ValueError:
                continue
    start = times.get("night_start", Settings.night_start)
    end = times.get("night_end", Settings.night_end)
    if times and start < end:
        kwargs.update(night_start=start, night_end=end)
    return Settings(**kwargs)


def load_settings(owner_id: int) -> Settings:
    from travel.accounts.models import UserPreference
    from travel.core.choices import DeviceClass

    value = (
        UserPreference.objects.filter(
            user_id=owner_id, key=PREFERENCE_KEY, device_class=DeviceClass.ANY
        )
        .values_list("value", flat=True)
        .first()
    )
    return parse_settings(value)


# --- Small helpers ------------------------------------------------------------------------------


def epoch(when: dt.datetime) -> float:
    return when.timestamp()


def instant(t: float) -> dt.datetime:
    return dt.datetime.fromtimestamp(t, dt.UTC)


def zone_name(zone: dt.tzinfo) -> str:
    """An IANA name for a zone: a gazetteer zone's own key, else `Etc/GMT±N` for a whole-hour
    offset (`Etc/GMT-9` is UTC+9), else UTC."""
    if isinstance(zone, ZoneInfo):
        return zone.key
    offset = zone.utcoffset(None) if zone is not None else None
    if offset is None:
        return "UTC"
    hours = round(offset.total_seconds() / 3600)
    return "Etc/UTC" if hours == 0 else f"Etc/GMT{-hours:+d}"


class Zones:
    """Zone at a location: the gazetteer's (home_detection.ZoneFinder), else solar."""

    def __init__(self) -> None:
        self.finder = ZoneFinder()

    def __call__(self, lon: float, lat: float) -> dt.tzinfo:
        return self.finder(lon, lat) or solar_zone(lon)


# --- Home reference -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Home:
    period_id: int
    kind: str
    lon: float
    lat: float


class HomeTimeline:
    """Which confirmed homes are a reference at a moment: the active set changes only at the
    periods' edges, so a sorted edge list and bisect answer each sample in O(log n)."""

    def __init__(self, spans: list[tuple[float, float, Home]]):
        self.spans = spans
        edges = sorted({-math.inf, math.inf, *(s for s, _, _ in spans), *(e for _, e, _ in spans)})
        self.edges = edges
        self.sets: list[tuple[Home, ...]] = [
            tuple(h for s, e, h in spans if s <= left < e) for left in edges
        ]

    def active(self, t: float) -> tuple[Home, ...]:
        return self.sets[bisect.bisect_right(self.edges, t) - 1]

    def __bool__(self) -> bool:
        return bool(self.spans)

    def covered_span(self) -> tuple[float, float] | None:
        if not self.spans:
            return None
        return min(s for s, _, _ in self.spans), max(e for _, e, _ in self.spans)


def load_homes(owner_id: int, person_id: int | None, zones: Zones) -> HomeTimeline:
    """The person's confirmed homes and long stays with a location (§11 step 1, D-160)."""
    if person_id is None:
        return HomeTimeline([])
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT id, kind, ST_X(point), ST_Y(point), valid_from, valid_to
              FROM history_homeperiod
             WHERE person_id = %s AND managed_by_id = %s AND status = 'confirmed'
               AND point IS NOT NULL AND kind IN ('home', 'long_stay')
             ORDER BY id
            """,
            [person_id, owner_id],
        )
        rows = cursor.fetchall()
    spans = []
    for pk, kind, lon, lat, valid_from, valid_to in rows:
        zone = zones(lon, lat)
        start = (
            dt.datetime.combine(valid_from, dt.time(), tzinfo=zone).timestamp()
            if valid_from
            else -math.inf
        )
        end = (
            dt.datetime.combine(valid_to + dt.timedelta(days=2), dt.time(), tzinfo=zone).timestamp()
            if valid_to
            else math.inf
        )
        spans.append((start, end, Home(pk, kind, lon, lat)))
    return HomeTimeline(spans)


def nearest_home(homes: tuple[Home, ...], lon: float, lat: float) -> tuple[float, Home]:
    best = min(homes, key=lambda h: metres((h.lon, h.lat), (lon, lat)))
    return metres((best.lon, best.lat), (lon, lat)), best


# --- Samples ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Seg:
    """A current Timeline segment (nesting level 0) of kind visit or activity."""

    id: int
    kind: str
    start: float
    end: float
    lon: float  # a visit's point, an activity's start
    lat: float
    lon2: float  # an activity's end (a visit: its point again)
    lat2: float
    activity_type: str
    distance_m: float | None
    place_id: str


@dataclass(frozen=True)
class Sample:
    t: float
    lon: float
    lat: float
    seg: int = 0  # 0: a point; else the Timeline segment it is an end of


def data_span(owner_id: int) -> tuple[float, float] | None:
    span = nights_mod.data_span(owner_id)
    if span is None:
        return None
    lo, hi = span
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT min(start_utc), max(end_utc) FROM history_timelinesegment"
            " WHERE owner_id = %s AND is_current AND kind = 'activity'",
            [owner_id],
        )
        a_lo, a_hi = cursor.fetchone()
    lo = min(x for x in (lo, a_lo) if x is not None)
    hi = max(x for x in (hi, a_hi) if x is not None)
    return epoch(lo), epoch(hi)


@dataclass(frozen=True)
class Feed:
    """Which raw history detection reads: every point source and the Timeline segments (the
    default), or one side of the bake-off's trip comparison (tracking.md §9.3, D-250)."""

    point_sources: frozenset[str] | None = None  # None: every source
    segments: bool = True


ALL_HISTORY = Feed()


def fetch_chunk(
    owner_id: int, lo: float, hi: float, feed: Feed = ALL_HISTORY
) -> tuple[list[Sample], dict[int, Seg]]:
    """Points and segment ends in [lo, hi), sorted by time, and the segments that overlap it.
    The explicit owner filter matters when this runs as the owner role (management command);
    under `travel_app` row-level security says the same."""
    start, end = instant(lo), instant(hi)
    samples: list[Sample] = []
    segs: dict[int, Seg] = {}
    sources = sorted(feed.point_sources) if feed.point_sources is not None else None
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT extract(epoch FROM ts)::float8, ST_X(geom), ST_Y(geom)
              FROM history_locationpoint
             WHERE owner_id = %s AND ts >= %s AND ts < %s
               AND (accuracy_m IS NULL OR accuracy_m <= %s)
               AND (%s::text[] IS NULL OR source = ANY(%s::text[]))
             ORDER BY ts
            """,
            [owner_id, start, end, MAX_ACCURACY_M, sources, sources],
        )
        samples.extend(Sample(t, lon, lat) for t, lon, lat in cursor.fetchall())
        if not feed.segments:
            return samples, segs
        cursor.execute(
            """
            SELECT id, kind, extract(epoch FROM start_utc)::float8,
                   extract(epoch FROM end_utc)::float8,
                   CASE WHEN kind = 'visit' THEN ST_X(ST_PointOnSurface(geom))
                        ELSE ST_X(ST_StartPoint(geom)) END,
                   CASE WHEN kind = 'visit' THEN ST_Y(ST_PointOnSurface(geom))
                        ELSE ST_Y(ST_StartPoint(geom)) END,
                   CASE WHEN kind = 'visit' THEN ST_X(ST_PointOnSurface(geom))
                        ELSE ST_X(ST_EndPoint(geom)) END,
                   CASE WHEN kind = 'visit' THEN ST_Y(ST_PointOnSurface(geom))
                        ELSE ST_Y(ST_EndPoint(geom)) END,
                   activity_type, distance_m, place_id
              FROM history_timelinesegment
             WHERE owner_id = %s AND is_current AND hierarchy_level = 0
               AND kind IN ('visit', 'activity') AND geom IS NOT NULL
               AND (kind = 'visit' OR GeometryType(geom) = 'LINESTRING')
               AND end_utc >= %s AND start_utc < %s
            """,
            [owner_id, start, end],
        )
        for row in cursor.fetchall():
            seg = Seg(*row[:8], row[8] or "", row[9], row[10] or "")  # type: ignore[call-arg]  # *row
            segs[seg.id] = seg
            if lo <= seg.start < hi:
                samples.append(Sample(seg.start, seg.lon, seg.lat, seg.id))
            if lo <= seg.end < hi:
                samples.append(Sample(seg.end, seg.lon2, seg.lat2, seg.id))
    samples.sort(key=lambda s: (s.t, s.seg))
    return samples, segs


# --- Excursions ----------------------------------------------------------------------------------


@dataclass
class Excursion:
    start: float
    start_kind: str  # "home" | "gap" (after a long silence or at the data's start) | "window"
    start_home: Home | None = None
    end: float = 0.0
    end_kind: str = ""  # "home" | "gap" | "data_end" | "window"
    end_home: Home | None = None
    samples: list[Sample] = field(default_factory=list)
    seg_ids: set[int] = field(default_factory=set)
    max_dist: float = 0.0
    far: tuple[float, float] | None = None
    last_away: float = 0.0

    def add(self, s: Sample, dist: float) -> None:
        self.samples.append(s)
        if s.seg:
            self.seg_ids.add(s.seg)
        if dist > self.max_dist:
            self.max_dist = dist
            self.far = (s.lon, s.lat)

    @property
    def truncated(self) -> bool:
        return "window" in (self.start_kind, self.end_kind)


class Scanner:
    """The excursion state machine over samples in time order (module docstring, step 2)."""

    def __init__(self, homes: HomeTimeline, settings: Settings, *, at_data_start: bool):
        self.homes = homes
        self.radius = settings.home_radius_m
        self.return_min = settings.stay_min_minutes * 60.0
        self.excursion: Excursion | None = None
        self.run: list[tuple[Sample, Home]] = []
        self.last_t: float | None = None
        self.unanchored_kind = "gap" if at_data_start else "window"
        self.closed: list[Excursion] = []

    def feed(self, s: Sample) -> None:
        active = self.homes.active(s.t)
        if not active:
            return  # no confirmed home here: nothing to measure against
        if self.last_t is not None and s.t - self.last_t > MAX_GAP:
            self._gap()
        self.last_t = s.t
        dist, home = nearest_home(active, s.lon, s.lat)
        if dist <= self.radius:
            self.run.append((s, home))
            return
        if self.run:
            first, last = self.run[0], self.run[-1]
            returned = (
                last[0].t - first[0].t >= self.return_min or s.t - last[0].t >= self.return_min
            )
            if self.excursion is not None and not returned:
                for sample, _ in self.run:  # passed by home: still the same trip
                    self.excursion.add(sample, 0.0)
            else:
                if self.excursion is not None:
                    self._close(min(first[0].t, self.excursion.last_away + DEPART_MAX), "home")
                    self.excursion.end_home = first[1]
                    self.closed.append(self.excursion)
                self.excursion = Excursion(
                    start=max(last[0].t, s.t - DEPART_MAX), start_kind="home", start_home=last[1]
                )
            self.run = []
        elif self.excursion is None:
            self.excursion = Excursion(start=s.t, start_kind=self.unanchored_kind)
        self.excursion.add(s, dist)
        self.excursion.last_away = s.t

    def _close(self, end: float, kind: str) -> None:
        assert self.excursion is not None
        self.excursion.end = max(end, self.excursion.start)
        self.excursion.end_kind = kind

    def _gap(self) -> None:
        """A silence longer than MAX_GAP: an open excursion ends (at a return if one was
        seen, else at its last sample, end unknown); nothing anchors what comes after."""
        if self.excursion is not None:
            if self.run:
                self._close(self.run[0][0].t, "home")
                self.excursion.end_home = self.run[0][1]
            else:
                self._close(self.excursion.last_away, "gap")
            self.closed.append(self.excursion)
            self.excursion = None
        self.run = []
        self.unanchored_kind = "gap"

    def finish(self, *, at_data_end: bool) -> None:
        if self.excursion is None:
            return
        if self.run:
            first, last = self.run[0], self.run[-1]
            if at_data_end or last[0].t - first[0].t >= self.return_min:
                self._close(first[0].t, "home")
                self.excursion.end_home = first[1]
            else:
                self._close(self.excursion.last_away, "window")
        else:
            self._close(self.excursion.last_away, "data_end" if at_data_end else "window")
        self.closed.append(self.excursion)
        self.excursion = None

    def take(self) -> list[Excursion]:
        out, self.closed = self.closed, []
        return out


# --- Nights and trips ---------------------------------------------------------------------------


@dataclass
class Night:
    night: dt.date
    start: float
    end: float
    state: str  # "away" | "inferred" | "unknown" | "home"


@dataclass
class Found:
    """A detected trip, before its legs and stops are planned."""

    kind: str  # overnight | day
    start: float
    end: float
    start_kind: str
    end_kind: str
    start_home: Home | None
    end_home: Home | None
    samples: list[Sample]
    seg_ids: set[int]
    nights: list[Night]
    max_dist: float
    far: tuple[float, float] | None


class Evaluator:
    def __init__(self, owner_id: int, homes: HomeTimeline, settings: Settings, zones: Zones):
        self.owner_id = owner_id
        self.homes = homes
        self.settings = settings
        self.zones = zones
        self.segs: dict[int, Seg] = {}

    # Night windows inside [start, end], each in the zone where the person was then.
    def night_windows(self, samples: list[Sample], start: float, end: float):
        times = [s.t for s in samples]
        first = instant(start).date() - dt.timedelta(days=1)
        last = instant(end).date() + dt.timedelta(days=1)
        night = first
        zone: dt.tzinfo | None = None
        while night <= last:
            ws, we = self._window(night, zone or self._zone_near(samples, times, start))
            zone = self._zone_near(samples, times, (ws + we) / 2)
            ws, we = self._window(night, zone)
            if ws >= start and we <= end:
                yield night, ws, we
            night += dt.timedelta(days=1)

    def _window(self, night: dt.date, zone: dt.tzinfo) -> tuple[float, float]:
        morning = night + dt.timedelta(days=1)
        ws = dt.datetime.combine(morning, self.settings.night_start, tzinfo=zone).timestamp()
        we = dt.datetime.combine(morning, self.settings.night_end, tzinfo=zone).timestamp()
        return ws, we

    def _zone_near(self, samples: list[Sample], times: list[float], t: float) -> dt.tzinfo:
        if not samples:
            return dt.UTC
        i = min(bisect.bisect_left(times, t), len(samples) - 1)
        if i > 0 and abs(times[i - 1] - t) < abs(times[i] - t):
            i -= 1
        return self.zones(samples[i].lon, samples[i].lat)

    def history(self, samples: list[Sample]) -> History:
        h = History()
        for s in samples:
            if s.seg == 0:
                h.times.append(s.t)
                h.coords.append((s.lon, s.lat))
        seen = set()
        for s in samples:
            seg = self.segs.get(s.seg)
            if seg is not None and seg.kind == "visit" and seg.id not in seen:
                seen.add(seg.id)
                h.visits.append(Visit(seg.start, seg.end, seg.lon, seg.lat))
        h.index_visits()
        return h

    def home_distance(self, t: float, lon: float, lat: float) -> float | None:
        active = self.homes.active(t)
        if not active:
            return None
        return nearest_home(active, lon, lat)[0]

    def classify(self, samples: list[Sample], start: float, end: float) -> list[Night]:
        history = self.history(samples)
        times = [s.t for s in samples]
        out = []
        for night, ws, we in self.night_windows(samples, start, end):
            located = nights_mod.locate_night(history, night, ws, we)
            if located is not None:
                dist = self.home_distance((ws + we) / 2, located.lon, located.lat)
                at_home = dist is not None and dist <= self.settings.home_radius_m
                state = "home" if at_home else "away"
            else:
                state = "unknown"
                before = bisect.bisect_left(times, ws) - 1
                after = bisect.bisect_right(times, we)
                far = self.settings.day_trip_min_km * 1000
                if 0 <= before and after < len(samples):
                    a, b = samples[before], samples[after]
                    da = self.home_distance(a.t, a.lon, a.lat)
                    db = self.home_distance(b.t, b.lon, b.lat)
                    if (
                        da is not None
                        and db is not None
                        and da >= far
                        and db >= far
                        and ws - a.t <= 12 * 3600
                        and b.t - we <= 12 * 3600
                    ):
                        state = "inferred"
            out.append(Night(night, ws, we, state))
        return out

    def evaluate(self, exc: Excursion) -> list[Found]:
        return self._evaluate(
            exc.start,
            exc.end,
            exc.start_kind,
            exc.end_kind,
            exc.start_home,
            exc.end_home,
            exc.samples,
        )

    def _evaluate(
        self, start, end, start_kind, end_kind, start_home, end_home, samples, depth=0
    ) -> list[Found]:
        if end <= start or not samples:
            return []
        s = self.settings
        long_enough = end - start >= s.day_trip_min_hours * 3600
        far_enough = self._reach(samples)[0] >= s.day_trip_min_km * 1000
        if not self._may_hold_night(samples, start, end) and not (long_enough and far_enough):
            return []  # most excursions: an errand, a day at work
        nights = self.classify(samples, start, end)
        home_night = next((n for n in nights if n.state == "home"), None)
        if home_night is not None and depth < 50:
            before = [x for x in samples if x.t < home_night.start]
            after = [x for x in samples if x.t > home_night.end]
            return self._evaluate(
                start, home_night.start, start_kind, "home", start_home, None, before, depth + 1
            ) + self._evaluate(
                home_night.end, end, "home", end_kind, None, end_home, after, depth + 1
            )
        if any(n.state in ("away", "inferred") for n in nights):
            return [
                self._found(
                    "overnight",
                    start,
                    end,
                    start_kind,
                    end_kind,
                    start_home,
                    end_home,
                    samples,
                    nights,
                )
            ]
        # No night away: day outings, cut at the unknown nights.
        out = []
        cuts = [(n.start, n.end) for n in nights if n.state == "unknown"]
        bounds = [start] + [x for c in cuts for x in c] + [end]
        for k in range(0, len(bounds), 2):
            lo, hi = bounds[k], bounds[k + 1]
            part = [x for x in samples if lo <= x.t <= hi]
            if not part:
                continue
            # A part ends where the history does, not at an unknown night's window.
            if k > 0:
                lo = part[0].t
            if k + 2 < len(bounds):
                hi = part[-1].t
            if hi - lo < s.day_trip_min_hours * 3600:
                continue
            if self._reach(part)[0] < s.day_trip_min_km * 1000:
                continue
            left = start_home if k == 0 else None
            came = end_home if k + 2 == len(bounds) else None
            if left is not None and came is not None and left.period_id != came.period_id:
                continue  # from one home to another without a night away: a transfer
            out.append(
                self._found(
                    "day",
                    lo,
                    hi,
                    start_kind if k == 0 else "night",
                    end_kind if k + 2 == len(bounds) else "night",
                    start_home if k == 0 else None,
                    end_home if k + 2 == len(bounds) else None,
                    part,
                    [],
                )
            )
        return out

    def _may_hold_night(self, samples: list[Sample], start: float, end: float) -> bool:
        """A cheap pre-check before locating nights: could a night window lie inside [start,
        end]? Any 24 hours hold one; otherwise test the windows in the zone of the middle
        sample, shifted up to 3 hours either way (the person may have changed zones)."""
        if end - start >= 86400:
            return True
        mid = samples[len(samples) // 2]
        zone = self.zones(mid.lon, mid.lat)
        slack = 3 * 3600
        night = instant(start).date() - dt.timedelta(days=1)
        while night <= instant(end).date():
            ws, we = self._window(night, zone)
            if max(start - ws, -slack) <= min(end - we, slack):
                return True
            night += dt.timedelta(days=1)
        return False

    def _reach(self, samples: list[Sample]) -> tuple[float, tuple[float, float] | None]:
        best, far = 0.0, None
        for x in samples:
            d = self.home_distance(x.t, x.lon, x.lat)
            if d is not None and d > best:
                best, far = d, (x.lon, x.lat)
        return best, far

    def _found(
        self, kind, start, end, start_kind, end_kind, start_home, end_home, samples, nights
    ) -> Found:
        dist, far = self._reach(samples)
        seg_ids = {x.seg for x in samples if x.seg}
        return Found(
            kind=kind,
            start=start,
            end=end,
            start_kind=start_kind,
            end_kind=end_kind,
            start_home=start_home,
            end_home=end_home,
            samples=samples,
            seg_ids=seg_ids,
            nights=nights,
            max_dist=dist,
            far=far,
        )


# --- Pieces, legs, stops ------------------------------------------------------------------------


@dataclass
class Piece:
    kind: str  # stay | move
    start: float
    end: float
    mode: str = ""
    lon: float = 0.0
    lat: float = 0.0
    seg_ids: list[int] = field(default_factory=list)
    place_id: str = ""
    source: str = "timeline"  # timeline | points
    distance_m: float | None = None


@dataclass
class PlannedStop:
    key: int  # index among the trip's stops
    lon: float
    lat: float
    start: float
    end: float
    kind: str  # lodging | visit
    tz: str
    seg_id: int | None
    place_id: str
    leg: int | None = None  # index of the leg it is attached to (a short stay inside it)


@dataclass
class PlannedLeg:
    mode: str
    start: float
    end: float
    start_tz: str
    end_tz: str
    seg_ids: list[int]
    coords: list[tuple[float, float]]
    distance_m: float
    origin_stop: int | None = None
    destination_stop: int | None = None
    origin_airport_id: int | None = None
    destination_airport_id: int | None = None
    sources: tuple[str, ...] = ()
    linked: bool = False


@dataclass
class Plan:
    found: Found
    legs: list[PlannedLeg]
    stops: list[PlannedStop]
    fingerprint: str = ""
    content_hash: str = ""
    start_tz: str = "UTC"
    end_tz: str = "UTC"

    @property
    def start_date(self) -> dt.date:
        return instant(self.found.start).astimezone(ZoneInfo(self.start_tz)).date()

    @property
    def end_date(self) -> dt.date:
        return max(
            self.start_date, instant(self.found.end).astimezone(ZoneInfo(self.end_tz)).date()
        )


def activity_mode(seg: Seg) -> str:
    mode = ACTIVITY_MODES.get(seg.activity_type.upper())
    if mode:
        return mode
    seconds = max(seg.end - seg.start, 1.0)
    length = seg.distance_m or metres((seg.lon, seg.lat), (seg.lon2, seg.lat2))
    return speed_mode(length / seconds, length)


def speed_mode(mps: float, step_m: float = 0.0) -> str:
    if step_m > JUMP_M or mps > DRIVE_MAX_MPS:
        return "flight"
    return "walk" if mps < WALK_MAX_MPS else "drive"


def stay_points(
    pts: list[tuple[float, float, float]], radius_m: float, min_s: float
) -> list[tuple[int, int]]:
    """Stay-point detection: index ranges [i, j] of points all within `radius_m` of point i
    that span at least `min_s` seconds."""
    out = []
    i, n = 0, len(pts)
    while i < n:
        j = i
        while j + 1 < n and metres(pts[i][1:], pts[j + 1][1:]) <= radius_m:
            j += 1
        if j > i and pts[j][0] - pts[i][0] >= min_s:
            out.append((i, j))
            i = j + 1
        else:
            i += 1
    return out


def speed_runs(
    pts: list[tuple[float, float, float]], min_mode_s: float
) -> list[tuple[float, float, str]]:
    """Moves between stays as (start, end, mode): each step's mode from the median speed of
    the steps within SPEED_WINDOW (a jump > 100 km is a flight), then runs shorter than the
    minimum mode time absorbed into the neighbour before (else after) them."""
    if len(pts) < 2:
        return []
    steps = []  # (t0, t1, speed, length)
    for a, b in itertools.pairwise(pts):
        dt_s = b[0] - a[0]
        if dt_s <= 0:
            continue
        length = metres(a[1:], b[1:])
        steps.append((a[0], b[0], length / dt_s, length))
    if not steps:
        return []
    mids = [(s[0] + s[1]) / 2 for s in steps]
    modes = []
    for k, step in enumerate(steps):
        if step[3] > JUMP_M:
            modes.append("flight")
            continue
        lo = bisect.bisect_left(mids, mids[k] - SPEED_WINDOW / 2)
        hi = bisect.bisect_right(mids, mids[k] + SPEED_WINDOW / 2)
        modes.append(speed_mode(statistics.median(s[2] for s in steps[lo:hi])))
    runs: list[list] = []
    for step, mode in zip(steps, modes, strict=True):
        if runs and runs[-1][2] == mode:
            runs[-1][1] = step[1]
        else:
            runs.append([step[0], step[1], mode])
    changed = True
    while changed and len(runs) > 1:
        changed = False
        for k, run in enumerate(runs):
            if run[1] - run[0] < min_mode_s:
                target = runs[k - 1] if k > 0 else runs[k + 1]
                target[0], target[1] = min(target[0], run[0]), max(target[1], run[1])
                del runs[k]
                # Neighbours of the same mode become one run.
                merged: list[list] = []
                for r in runs:
                    if merged and merged[-1][2] == r[2]:
                        merged[-1][1] = r[1]
                    else:
                        merged.append(r)
                runs = merged
                changed = True
                break
    return [tuple(r) for r in runs]


class Planner:
    def __init__(self, evaluator: Evaluator, linked: set[int], airports: AirportFinder):
        self.ev = evaluator
        self.settings = evaluator.settings
        self.zones = evaluator.zones
        self.linked = linked
        self.airports = airports

    def pieces(self, found: Found, segs: dict[int, Seg]) -> list[Piece]:
        s = self.settings
        start, end = found.start, found.end
        stay_min = s.stay_min_minutes * 60.0
        pieces: list[Piece] = []
        covered: list[tuple[float, float]] = []
        moved_to = start  # where the last activity ended: overlapping moves are clipped
        for seg in sorted((segs[i] for i in found.seg_ids if i in segs), key=lambda g: g.start):
            lo, hi = max(seg.start, start), min(seg.end, end)
            if seg.kind == "activity":
                lo = max(lo, moved_to)
            if hi <= lo:
                continue
            covered.append((lo, hi))
            if seg.kind == "visit":
                if hi - lo >= stay_min:
                    pieces.append(
                        Piece(
                            "stay",
                            lo,
                            hi,
                            lon=seg.lon,
                            lat=seg.lat,
                            seg_ids=[seg.id],
                            place_id=seg.place_id,
                        )
                    )
                continue
            pieces.append(
                Piece(
                    "move",
                    lo,
                    hi,
                    mode=activity_mode(seg),
                    seg_ids=[seg.id],
                    lon=seg.lon,
                    lat=seg.lat,
                    distance_m=seg.distance_m,
                )
            )
            moved_to = hi
        covered.sort()
        # Stretches no segment covers: from the points.
        points = [(x.t, x.lon, x.lat) for x in found.samples if x.seg == 0]
        times = [p[0] for p in points]
        for lo, hi in _uncovered(start, end, covered):
            if hi - lo < GAP_MIN:
                continue
            pts = points[bisect.bisect_left(times, lo) : bisect.bisect_right(times, hi)]
            pieces.extend(self._from_points(pts))
        pieces.sort(key=lambda p: (p.start, p.kind != "stay"))
        # Overlapping stays (a visit and a points stay) keep the first.
        out: list[Piece] = []
        for p in pieces:
            if out and p.start < out[-1].end and p.kind == out[-1].kind == "stay":
                continue
            out.append(p)
        return self._absorb_blips(out)

    def _from_points(self, pts: list[tuple[float, float, float]]) -> list[Piece]:
        s = self.settings
        if len(pts) < 2:
            return []
        out: list[Piece] = []
        stays = stay_points(pts, s.stay_radius_m, s.stay_min_minutes * 60.0)
        k = 0
        for i, j in [*stays, (len(pts), len(pts))]:
            move = pts[k : i + 1] if i < len(pts) else pts[k:]
            for lo, hi, mode in speed_runs(move, s.min_mode_minutes * 60.0):
                out.append(Piece("move", lo, hi, mode=mode, source="points"))
            if i < len(pts):
                stay = pts[i : j + 1]
                lon = sum(p[1] for p in stay) / len(stay)
                lat = sum(p[2] for p in stay) / len(stay)
                out.append(
                    Piece("stay", stay[0][0], stay[-1][0], lon=lon, lat=lat, source="points")
                )
                k = j
        return out

    def _absorb_blips(self, pieces: list[Piece]) -> list[Piece]:
        min_s = self.settings.min_mode_minutes * 60.0
        out = list(pieces)
        k = 0
        while k < len(out):
            p = out[k]
            if p.kind == "move" and p.end - p.start < min_s:
                prev = out[k - 1] if k > 0 and out[k - 1].kind == "move" else None
                nxt = out[k + 1] if k + 1 < len(out) and out[k + 1].kind == "move" else None
                target = prev or nxt
                if target is not None and target.mode != p.mode:
                    target.start, target.end = min(target.start, p.start), max(target.end, p.end)
                    target.seg_ids = sorted({*target.seg_ids, *p.seg_ids})
                    del out[k]
                    continue
            k += 1
        return out

    def plan(self, found: Found, segs: dict[int, Seg]) -> Plan:
        pieces = self.pieces(found, segs)
        stops: list[PlannedStop] = []
        legs: list[PlannedLeg] = []
        current: PlannedLeg | None = None
        pending: list[int] = []  # short stays since the current leg's last move
        last_stop: int | None = None
        points = [(x.t, x.lon, x.lat) for x in found.samples if x.seg == 0]
        times = [p[0] for p in points]
        nights = [(n.start + n.end) / 2 for n in found.nights]
        for p in pieces:
            if p.kind == "stay":
                zone = zone_name(self.zones(p.lon, p.lat))
                lodging = any(p.start <= mid <= p.end for mid in nights) or (
                    p.end - p.start >= 6 * 3600 and self._holds_night(p)
                )
                stop = PlannedStop(
                    key=len(stops),
                    lon=p.lon,
                    lat=p.lat,
                    start=p.start,
                    end=p.end,
                    kind="lodging" if lodging else "visit",
                    tz=zone,
                    seg_id=p.seg_ids[0] if p.seg_ids else None,
                    place_id=p.place_id,
                )
                stops.append(stop)
                if current is not None and p.end - p.start < LEG_SPLIT_STAY:
                    pending.append(stop.key)
                else:
                    if current is not None:
                        current.destination_stop = pending[0] if pending else stop.key
                    current, pending = None, []
                last_stop = stop.key
                continue
            if current is not None and current.mode == p.mode:
                for key in pending:
                    stops[key].leg = len(legs) - 1
                pending = []
                current.end = p.end
                current.seg_ids.extend(p.seg_ids)
                current.sources = (*current.sources, p.source)
                if p.distance_m:
                    current.distance_m += p.distance_m
                continue
            if current is not None:
                current.destination_stop = pending[0] if pending else None
            current = PlannedLeg(
                mode=p.mode,
                start=p.start,
                end=p.end,
                start_tz="",
                end_tz="",
                seg_ids=list(p.seg_ids),
                coords=[],
                distance_m=p.distance_m or 0.0,
                origin_stop=pending[-1] if pending else last_stop,
                sources=(p.source,),
            )
            pending = []
            legs.append(current)
            last_stop = None
        if current is not None and pending:
            current.destination_stop = pending[0]
        for leg in legs:
            self._geometry(leg, points, times, stops, segs)
            # A flight leg already stands for these segments (D-123): the writer keeps that
            # leg instead of making one (the plan, and so its hash, stays the same either way).
            leg.linked = any(sid in self.linked for sid in leg.seg_ids)
        plan = Plan(found, legs, stops)
        first = found.samples[0]
        last = found.samples[-1]
        plan.start_tz = zone_name(self.zones(first.lon, first.lat))
        if found.start_home is not None:
            plan.start_tz = zone_name(self.zones(found.start_home.lon, found.start_home.lat))
        plan.end_tz = zone_name(self.zones(last.lon, last.lat))
        if found.end_home is not None:
            plan.end_tz = zone_name(self.zones(found.end_home.lon, found.end_home.lat))
        plan.fingerprint = fingerprint(self.ev.owner_id, found.start, found.end)
        plan.content_hash = content_hash(plan)
        return plan

    def _holds_night(self, p: Piece) -> bool:
        zone = self.zones(p.lon, p.lat)
        day = instant(p.start).astimezone(zone).date()
        while True:
            ws, we = self.ev._window(day - dt.timedelta(days=1), zone)
            if ws > p.end:
                return False
            if p.start <= (ws + we) / 2 <= p.end:
                return True
            day += dt.timedelta(days=1)

    def _geometry(self, leg, points, times, stops, segs) -> None:
        pts = points[bisect.bisect_left(times, leg.start) : bisect.bisect_right(times, leg.end)]
        coords = [(lon, lat) for _, lon, lat in pts]
        if len(coords) < 2:
            coords = []
            for sid in leg.seg_ids:
                seg = segs.get(sid)
                if seg is not None and seg.kind == "activity":
                    coords.extend([(seg.lon, seg.lat), (seg.lon2, seg.lat2)])
        if leg.origin_stop is not None:
            o = stops[leg.origin_stop]
            coords.insert(0, (o.lon, o.lat))
        if leg.destination_stop is not None:
            d = stops[leg.destination_stop]
            coords.append((d.lon, d.lat))
        deduped: list[tuple[float, float]] = []
        for c in coords:
            if not deduped or deduped[-1] != c:
                deduped.append(c)
        if len(deduped) > MAX_ROUTE_POINTS:
            step = math.ceil(len(deduped) / MAX_ROUTE_POINTS)
            deduped = [*deduped[::step], deduped[-1]]
        leg.coords = deduped
        if not leg.distance_m:
            leg.distance_m = sum(metres(a, b) for a, b in itertools.pairwise(deduped))
        if deduped:
            leg.start_tz = zone_name(self.zones(*deduped[0]))
            leg.end_tz = zone_name(self.zones(*deduped[-1]))
        else:
            leg.start_tz = leg.end_tz = "UTC"
        if leg.mode == "flight" and len(deduped) >= 2:
            leg.origin_airport_id = self.airports.near(*deduped[0])
            leg.destination_airport_id = self.airports.near(*deduped[-1])
            if leg.origin_airport_id == leg.destination_airport_id:
                leg.origin_airport_id = leg.destination_airport_id = None


def _uncovered(start: float, end: float, covered: list[tuple[float, float]]):
    cursor = start
    for lo, hi in covered:
        if lo > cursor:
            yield cursor, min(lo, end)
        cursor = max(cursor, hi)
        if cursor >= end:
            return
    if cursor < end:
        yield cursor, end


class AirportFinder:
    """The nearest airport with an IATA code within 30 km (cached per 0.01°)."""

    def __init__(self) -> None:
        self.cache: dict[tuple[float, float], int | None] = {}

    def near(self, lon: float, lat: float) -> int | None:
        key = (round(lon, 2), round(lat, 2))
        if key not in self.cache:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id, ST_DistanceSphere(point, p) AS d
                      FROM geo_airport, ST_SetSRID(ST_MakePoint(%s, %s), 4326) AS p
                     WHERE iata_code <> '' AND closed_on IS NULL
                       AND type IN ('large_airport', 'medium_airport', 'small_airport')
                     ORDER BY point <-> p
                     LIMIT 5
                    """,
                    [lon, lat],
                )
                rows = [r for r in cursor.fetchall() if r[1] <= AIRPORT_RADIUS_M]
            self.cache[key] = rows[0][0] if rows else None
        return self.cache[key]


# --- Identity -----------------------------------------------------------------------------------


def _hour(t: float) -> str:
    return instant(round(t / 3600.0) * 3600.0).isoformat()


def fingerprint(owner_id: int, start: float, end: float) -> str:
    """§11 step 8: hash(owner, start rounded to 1 h, end rounded to 1 h)."""
    return hashlib.sha256(f"detected:{owner_id}:{_hour(start)}:{_hour(end)}".encode()).hexdigest()


def content_hash(plan: Plan) -> str:
    """What the candidate is built from: its legs and stops (to the minute, segment ids,
    positions to ~10 m) and the algorithm. Unchanged = nothing to rebuild."""
    body = {
        "algorithm": ALGORITHM,
        "kind": plan.found.kind,
        "legs": [
            [
                leg.mode,
                round(leg.start / 60),
                round(leg.end / 60),
                sorted(leg.seg_ids),
                leg.origin_stop,
                leg.destination_stop,
                len(leg.coords),
            ]
            for leg in plan.legs
        ],
        "stops": [
            [
                round(s.lon, 4),
                round(s.lat, 4),
                round(s.start / 60),
                round(s.end / 60),
                s.kind,
                s.seg_id,
                s.leg,
            ]
            for s in plan.stops
        ],
    }
    blob = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


# --- Running over a window ----------------------------------------------------------------------


@dataclass
class Detection:
    plans: list[Plan]
    truncated: list[tuple[float, float]]  # excursions cut by the window's edges
    excursions: int = 0
    no_reference: bool = False
    found: list[Found] = field(default_factory=list)  # with plan=False: the trips unplanned


def _chunks(lo: float, hi: float) -> Iterator[tuple[float, float]]:
    step = CHUNK_DAYS * 86400.0
    t = lo
    while t < hi:
        yield t, min(hi, t + step)
        t += step


def detect(
    owner_id: int,
    homes: HomeTimeline,
    settings: Settings,
    window: tuple[float, float],
    span: tuple[float, float],
    linked: Iterable[int] = (),
    zones: Zones | None = None,
    *,
    feed: Feed = ALL_HISTORY,
    plan: bool = True,
) -> Detection:
    """Trips whose excursions lie in `window` (UTC epoch seconds); `span` is the owner's
    data span, which says whether the window's edges are the data's. `feed` limits the history
    read; without `plan` the trips are only found (`Detection.found`), not planned into legs
    and stops (the trip comparison needs only their times)."""
    zones = zones or Zones()
    lo, hi = window
    evaluator = Evaluator(owner_id, homes, settings, zones)
    planner = Planner(evaluator, set(linked), AirportFinder())
    scanner = Scanner(homes, settings, at_data_start=lo <= span[0])
    result = Detection(plans=[], truncated=[], no_reference=not homes)
    if not homes:
        return result
    segs: dict[int, Seg] = {}

    def handle(excursions: list[Excursion]) -> None:
        for exc in excursions:
            result.excursions += 1
            if exc.truncated:
                result.truncated.append((exc.start, exc.end))
                continue
            for found in evaluator.evaluate(exc):
                if plan:
                    result.plans.append(planner.plan(found, segs))
                else:
                    # Only the ends are kept (for their zones): don't hold every point.
                    found.samples = found.samples[:1] + found.samples[-1:]
                    result.found.append(found)
        # Segments no open excursion can still use are dropped as the scan moves on.
        keep = scanner.excursion.seg_ids if scanner.excursion is not None else set()
        horizon = (scanner.last_t or lo) - MAX_GAP
        for sid in [k for k, v in segs.items() if v.end < horizon and k not in keep]:
            del segs[sid]

    for c_lo, c_hi in _chunks(lo, hi):
        samples, chunk_segs = fetch_chunk(owner_id, c_lo, c_hi, feed)
        segs.update(chunk_segs)
        evaluator.segs = segs
        for s in samples:
            scanner.feed(s)
        handle(scanner.take())
    scanner.finish(at_data_end=hi >= span[1])
    handle(scanner.take())
    return result
