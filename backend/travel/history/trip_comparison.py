"""Trip comparison for the tracking bake-off (tracking.md §9.3; work-order item 22, D-250).

Trip detection (§11, `trip_detection.detect`) runs twice over the same window: once on Google's
history (its points and the Timeline's segments) and once on self-hosted tracking's points. The
trips each finds are compared:

- **Matching.** Trips of the two sources that overlap in time belong together; a chain of
  overlaps is one row (the overlap graph's connected components). One trip on each side is
  `matched`; more on either side is `split` (both saw the travel but cut it differently); a
  trip with nothing on the other side is `only_google` or `only_tracking`, a trip the other
  source missed.
- **Boundaries.** For a row with trips on both sides, the start delta is tracking's first start
  minus Google's first start, the end delta tracking's last end minus Google's last end, in
  seconds of absolute time (so a DST change never adds an hour). A delta over
  `BOUNDARY_MINUTES` is a boundary difference.
- **Fair window.** Only stretches where both sources have data can be compared: a row any of
  whose trips reaches outside the span both sources cover is `outside` and counts as neither
  missed nor different (Google's trip that began before the tracker was installed, say).

It is read-only: no candidate, run record or row is written, so it can run on every page
load. The user's own detection settings and confirmed homes apply. Nothing is logged.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from django.db import connection

from . import trip_detection as detection
from .coverage import GROUPS
from .models import CoverageSource

BOUNDARY_MINUTES = 30
PAD_DAYS = 14  # history read around the range, so trips crossing its edges are whole
MAX_DAYS = 400

SOURCES = ("google", "tracking")
FEEDS = {
    "google": detection.Feed(point_sources=GROUPS[CoverageSource.GOOGLE], segments=True),
    "tracking": detection.Feed(point_sources=GROUPS[CoverageSource.TRACKING], segments=False),
}


@dataclass
class TripSpan:
    source: str
    kind: str  # overnight | day
    start: float
    end: float
    start_tz: str
    end_tz: str
    start_known: bool
    end_known: bool
    nights_away: int
    max_distance_km: float

    def local(self, t: float, tz: str) -> dt.datetime:
        return detection.instant(t).astimezone(ZoneInfo(tz))

    @property
    def start_date(self) -> dt.date:
        return self.local(self.start, self.start_tz).date()

    @property
    def end_date(self) -> dt.date:
        return self.local(self.end, self.end_tz).date()


@dataclass
class Row:
    status: str  # matched | split | only_google | only_tracking | outside
    google: list[TripSpan]
    tracking: list[TripSpan]
    start_delta_s: int | None = None
    end_delta_s: int | None = None

    @property
    def boundary_differs(self) -> bool:
        limit = BOUNDARY_MINUTES * 60
        return any(d is not None and abs(d) > limit for d in (self.start_delta_s, self.end_delta_s))

    @property
    def start(self) -> float:
        return min(t.start for t in (*self.google, *self.tracking))


@dataclass
class Comparison:
    status: str  # ok | no_home_reference | no_google | no_tracking | no_overlap
    shared_from: dt.datetime | None = None
    shared_to: dt.datetime | None = None
    rows: list[Row] = field(default_factory=list)

    def count(self, *statuses: str) -> int:
        return sum(1 for r in self.rows if r.status in statuses)

    @property
    def boundary_differences(self) -> int:
        return sum(1 for r in self.rows if r.status in ("matched", "split") and r.boundary_differs)


def source_span(owner_id: int, feed: detection.Feed) -> tuple[float, float] | None:
    """First and last moment of one source's history (all of it): the edges detection treats
    as the data's own start and end."""
    sources = sorted(feed.point_sources or ())
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT min(ts), max(ts) FROM history_locationpoint
             WHERE owner_id = %s AND source = ANY(%s::text[])
            """,
            [owner_id, sources],
        )
        lo, hi = cursor.fetchone()
        if feed.segments:
            cursor.execute(
                """
                SELECT min(start_utc), max(end_utc) FROM history_timelinesegment
                 WHERE owner_id = %s AND is_current AND kind IN ('visit', 'activity')
                """,
                [owner_id],
            )
            s_lo, s_hi = cursor.fetchone()
            lo = min((x for x in (lo, s_lo) if x is not None), default=None)
            hi = max((x for x in (hi, s_hi) if x is not None), default=None)
    if lo is None or hi is None:
        return None
    return lo.timestamp(), hi.timestamp()


def _span(source: str, found: detection.Found, zones: detection.Zones) -> TripSpan:
    def zone_at(home: detection.Home | None, sample: detection.Sample | None) -> str:
        if home is not None:
            return detection.zone_name(zones(home.lon, home.lat))
        if sample is not None:
            return detection.zone_name(zones(sample.lon, sample.lat))
        return "UTC"

    first = found.samples[0] if found.samples else None
    last = found.samples[-1] if found.samples else None
    return TripSpan(
        source=source,
        kind=found.kind,
        start=found.start,
        end=found.end,
        start_tz=zone_at(found.start_home, first),
        end_tz=zone_at(found.end_home, last),
        start_known=found.start_kind == "home",
        end_known=found.end_kind == "home",
        nights_away=sum(1 for n in found.nights if n.state in ("away", "inferred")),
        max_distance_km=round(found.max_dist / 1000, 1),
    )


def match(google: list[TripSpan], tracking: list[TripSpan]) -> list[Row]:
    """Rows from the two sources' trips: connected components of "overlaps in time" (a trip
    of one source never overlaps another of the same source)."""
    trips = sorted([*google, *tracking], key=lambda t: (t.start, t.end, t.source))
    rows: list[Row] = []
    group: list[TripSpan] = []
    reach = float("-inf")
    for trip in trips:
        # Sorted by start, a component ends when the next trip starts at or after the
        # furthest end so far (touching trips don't overlap).
        if group and trip.start >= reach:
            rows.append(_row(group))
            group, reach = [], float("-inf")
        group.append(trip)
        reach = max(reach, trip.end)
    if group:
        rows.append(_row(group))
    return rows


def _row(group: list[TripSpan]) -> Row:
    g = [t for t in group if t.source == "google"]
    k = [t for t in group if t.source == "tracking"]
    if not k:
        return Row("only_google", g, k)
    if not g:
        return Row("only_tracking", g, k)
    status = "matched" if len(g) == len(k) == 1 else "split"
    return Row(
        status,
        g,
        k,
        start_delta_s=round(min(t.start for t in k) - min(t.start for t in g)),
        end_delta_s=round(max(t.end for t in k) - max(t.end for t in g)),
    )


def compare(owner_id: int, person_id: int | None, first: dt.date, last: dt.date) -> Comparison:
    """Compare the trips Google's and self-hosted history find for local days `first`..`last`
    (rows with a trip touching them). Runs as the owner (RLS); writes nothing."""
    spans = {name: source_span(owner_id, feed) for name, feed in FEEDS.items()}
    if spans["tracking"] is None:
        return Comparison("no_tracking")
    if spans["google"] is None:
        return Comparison("no_google")
    shared = (
        max(spans["google"][0], spans["tracking"][0]),
        min(spans["google"][1], spans["tracking"][1]),
    )
    out = Comparison(
        "ok", shared_from=detection.instant(shared[0]), shared_to=detection.instant(shared[1])
    )
    if shared[0] >= shared[1]:
        out.status = "no_overlap"
        return out
    zones = detection.Zones()
    homes = detection.load_homes(owner_id, person_id, zones)
    if not homes:
        out.status = "no_home_reference"
        return out
    settings = detection.load_settings(owner_id)
    # Local days in any zone lie within a day of their UTC date.
    lo = dt.datetime.combine(first, dt.time(), tzinfo=dt.UTC).timestamp() - 86400
    hi = dt.datetime.combine(last, dt.time(), tzinfo=dt.UTC).timestamp() + 2 * 86400
    pad = PAD_DAYS * 86400.0
    found: dict[str, list[TripSpan]] = {}
    for name, feed in FEEDS.items():
        span = spans[name]
        window = (max(span[0], lo - pad), min(span[1], hi + pad))
        if window[0] >= window[1]:
            found[name] = []
            continue
        result = detection.detect(
            owner_id, homes, settings, window, span, (), zones, feed=feed, plan=False
        )
        found[name] = [_span(name, f, zones) for f in result.found]
    for row in match(found["google"], found["tracking"]):
        trips = [*row.google, *row.tracking]
        if not any(t.start_date <= last and t.end_date >= first for t in trips):
            continue
        if any(t.start < shared[0] or t.end > shared[1] for t in trips):
            row.status = "outside"
            row.start_delta_s = row.end_delta_s = None
        out.rows.append(row)
    out.rows.sort(key=lambda r: r.start)
    return out
