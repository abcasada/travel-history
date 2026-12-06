"""Which time zone a photo's camera clock was in, when the photo doesn't say (photos.md §16.1).

A camera that wrote no OffsetTimeOriginal recorded only a wall-clock time. The trip says where
its people were: every leg end and stop carries an IANA zone with a UTC time. The photo's zone is
the one the trip was in at that moment, read in that same zone (a zone is consistent when the
trip's latest event at or before the photo, read in it, is in it). With no consistent zone, the
zone the trip was in at the photo's time read as UTC; with no zones at all, none.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from travel.trips.models import Leg, Stop


def _zone(name: str) -> ZoneInfo | None:
    try:
        return ZoneInfo(name) if name else None
    except (ZoneInfoNotFoundError, ValueError):
        return None


def trip_events(trip_id: int) -> list[tuple[dt.datetime, str]]:
    """(UTC time, zone name) of every timed leg end and stop of the trip, in time order."""
    events: list[tuple[dt.datetime, str]] = []
    for start, start_tz, end, end_tz in Leg.objects.filter(trip_id=trip_id).values_list(
        "start_utc", "start_tz", "end_utc", "end_tz"
    ):
        events += [(when, tz) for when, tz in ((start, start_tz), (end, end_tz)) if when and tz]
    for arrive, depart, tz in Stop.objects.filter(trip_id=trip_id).values_list(
        "arrive_utc", "depart_utc", "tz"
    ):
        events += [(when, tz) for when in (arrive, depart) if when and tz]
    return sorted((when, tz) for when, tz in events if _zone(tz) is not None)


def zone_at(events: list[tuple[dt.datetime, str]], when: dt.datetime) -> str | None:
    """The zone of the latest event at or before `when` (before the trip: its first zone)."""
    if not events:
        return None
    current = events[0][1]
    for at, tz in events:
        if at > when:
            break
        current = tz
    return current


def zone_for_local(events: list[tuple[dt.datetime, str]], local: dt.datetime) -> str | None:
    """The trip's zone for a naive wall-clock time (see the module docstring)."""
    for name in dict.fromkeys(tz for _, tz in events):  # distinct, in time order
        when = local.replace(tzinfo=_zone(name)).astimezone(dt.UTC)
        if zone_at(events, when) == name:
            return name
    return zone_at(events, local.replace(tzinfo=dt.UTC))
