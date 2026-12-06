"""Flights against Google Timeline (docs/design/flights.md §12.4, milestone 3.4, D-123).

A Timeline `FLYING` activity of the owner overlapping a flight leg's time window (±2 h) whose
start and end lie within 30 km of the leg's airports is the same flight seen twice. It is linked
to that leg (added to `leg.source_segments`) instead of becoming a second leg: trip detection
(item 18) leaves segments found in `linked_segment_ids` alone.

Links are only ever added. A Timeline re-import that gives the segment a new version adds the
new version too (the old id stays, rule 6); a confirmed trip whose segment changed is flagged by
the Timeline importer, never changed (rule 7).
"""

from __future__ import annotations

import datetime as dt

from django.db import connection

from travel.core.choices import DatePrecision, TravelMode
from travel.trips.models import Leg

WINDOW = dt.timedelta(hours=2)
RADIUS_M = 30_000
# Without an arrival time, a flight is assumed to last its distance at this speed plus taxiing.
CRUISE_KMH = 800
TAXI = dt.timedelta(minutes=30)

_FLYING = """
SELECT s.id
FROM history_timelinesegment s
WHERE s.owner_id = %(owner)s AND s.is_current AND s.kind = 'activity'
  AND s.activity_type = 'FLYING'
  AND s.time_range && tstzrange(%(start)s, %(end)s, '[]')
  AND GeometryType(s.geom) = 'LINESTRING'
  AND ST_DWithin(ST_StartPoint(s.geom)::geography, %(origin)s::geography, %(radius)s)
  AND ST_DWithin(ST_EndPoint(s.geom)::geography, %(destination)s::geography, %(radius)s)
ORDER BY lower(s.time_range), s.id
"""


def window(leg: Leg) -> tuple[dt.datetime, dt.datetime] | None:
    """The leg's time window widened by 2 h each side; a date-only leg spans its local day."""
    if leg.start_utc is None or leg.time_precision not in (DatePrecision.EXACT, DatePrecision.DAY):
        return None
    start = leg.start_utc
    if leg.end_utc is not None and leg.time_precision == DatePrecision.EXACT:
        end = leg.end_utc
    else:
        hours = (leg.distance_m or 0) / 1000 / CRUISE_KMH
        end = start + dt.timedelta(hours=hours) + TAXI
        if leg.time_precision == DatePrecision.DAY:
            end += dt.timedelta(days=1)  # departing any time that local day
    return start - WINDOW, end + WINDOW


def linked_segment_ids(
    owner_id: int, exclude_trip_ids: set[int] | frozenset = frozenset()
) -> set[int]:
    """Every segment already standing for one of the owner's legs. Trip detection passes the
    unreviewed candidates it may rebuild as `exclude_trip_ids`: their segments are its own
    earlier guess, not someone else's claim (item 18, D-200)."""
    ids: set[int] = set()
    rows = Leg.objects.filter(trip__owner_id=owner_id).exclude(source_segments=[])
    if exclude_trip_ids:
        rows = rows.exclude(trip_id__in=list(exclude_trip_ids))
    for source_segments in rows.values_list("source_segments", flat=True):
        ids.update(source_segments)
    return ids


def flying_segments(owner_id: int, leg: Leg) -> list[int]:
    span = window(leg)
    if span is None or leg.origin_airport is None or leg.destination_airport is None:
        return []
    with connection.cursor() as cursor:
        cursor.execute(
            _FLYING,
            {
                "owner": owner_id,
                "start": span[0],
                "end": span[1],
                "origin": leg.origin_airport.point.ewkt,
                "destination": leg.destination_airport.point.ewkt,
                "radius": RADIUS_M,
            },
        )
        return [row[0] for row in cursor.fetchall()]


def link_flying_segments(owner_id: int) -> int:
    """Link the owner's FLYING segments to the flight legs of the owner's trips. Runs as the
    owner (segments are own-only raw history). Returns how many links were added."""
    taken = linked_segment_ids(owner_id)
    added = 0
    legs = (
        Leg.objects.filter(
            trip__owner_id=owner_id,
            mode=TravelMode.FLIGHT,
            origin_airport__isnull=False,
            destination_airport__isnull=False,
        )
        .select_related("origin_airport", "destination_airport")
        .order_by("start_utc", "pk")
    )
    for leg in legs:
        new = [s for s in flying_segments(owner_id, leg) if s not in taken]
        if not new:
            continue
        taken.update(new)
        Leg.objects.filter(pk=leg.pk).update(source_segments=[*leg.source_segments, *new])
        added += len(new)
    return added
