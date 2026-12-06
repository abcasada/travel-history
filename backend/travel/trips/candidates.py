"""Reviewing trip candidates: confirm, split, reject (milestone 3.3, D-123).

Candidates are trips with status `candidate` that an importer guessed (flight grouping now, trip
detection later). They are private to their owner until confirmed. These functions are generic
over a candidate's source so the review queue (item 19) can call them for every kind; callers
check `policy.can_review_candidate` first, and row-level security (owner-only on a private
trip) checks again.
"""

from __future__ import annotations

import datetime as dt
import zoneinfo
from collections.abc import Callable

from django.db import connection
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange

from travel.core.choices import Visibility
from travel.media.models import Media

from .models import (
    Leg,
    LegParticipantOverride,
    RejectedCandidate,
    Route,
    Stop,
    TrackContribution,
    Trip,
    TripNote,
    TripParticipant,
)
from .services import TripError, create_trip, guarded_write, invalid, touch

# Leg columns copied when a split moves a leg to the new trip (its id, trip, sequence and
# current route are set anew).
_NOT_COPIED = {"id", "trip", "sequence", "current_route", "created_at", "updated_at"}

_COPY_SIMPLIFIED = """
INSERT INTO trips_routesimplified (route_id, zoom, geom)
SELECT %s, zoom, geom FROM trips_routesimplified WHERE route_id = %s
"""


def confirm(trip: Trip) -> Trip:
    """The candidate becomes a confirmed trip. A candidate still private as it was made takes
    the visibility a new trip would get (the purpose's default, else participants), so
    confirming shares it as any trip of the owner is shared; one whose visibility the owner
    already chose keeps it."""
    trip.status = Trip.Status.CONFIRMED
    if trip.visibility == Visibility.PRIVATE and trip.source != Trip.Source.MANUAL:
        trip.visibility = (
            trip.purpose.default_visibility if trip.purpose else Visibility.PARTICIPANTS
        )
        if trip.visibility == Visibility.PUBLIC:  # F-10 (D-109): nothing turns public yet
            trip.visibility = Visibility.PARTICIPANTS
    trip.edited_in_app_at = dt.datetime.now(dt.UTC)
    with guarded_write():
        trip.save()
    return trip


def reject(user, trip: Trip) -> None:
    """Delete the candidate and remember its fingerprint so the same guess doesn't come back.
    Importers' links to its legs become empty (DB set-null), which keeps their records out of
    later groupings (rule 7)."""
    with guarded_write():
        if trip.detection_fingerprint:
            start = dt.datetime.combine(trip.start_date, dt.time.min, dt.UTC)
            end = dt.datetime.combine(trip.end_date, dt.time.max, dt.UTC)
            RejectedCandidate.objects.get_or_create(
                owner_id=user.pk,
                fingerprint=trip.detection_fingerprint,
                defaults={"time_range": DateTimeTZRange(start, end, "[]")},
            )
        deleted, _ = Trip.objects.filter(pk=trip.pk).delete()
    if not deleted:
        raise TripError(403, "not allowed")


def _local_date(when: dt.datetime | None, zone: str) -> dt.date | None:
    if when is None:
        return None
    try:
        return when.astimezone(zoneinfo.ZoneInfo(zone) if zone else dt.UTC).date()
    except zoneinfo.ZoneInfoNotFoundError:
        return when.astimezone(dt.UTC).date()


def leg_dates(legs: list[Leg]) -> tuple[dt.date, dt.date] | None:
    days = [
        day
        for leg in legs
        for day in (_local_date(leg.start_utc, leg.start_tz), _local_date(leg.end_utc, leg.end_tz))
        if day is not None
    ]
    return (min(days), max(days)) if days else None


def _check_splittable(trip: Trip) -> None:
    others = (
        Stop.objects.filter(trip=trip).exists()
        or Leg.objects.filter(trip=trip, is_contribution=True).exists()
        or TripNote.objects.filter(trip=trip).exists()
        or Media.objects.filter(trip=trip).exists()
        or TrackContribution.objects.filter(trip=trip).exists()
    )
    if others:
        raise invalid("only a candidate made of legs alone can be split here")


def _copy_leg(user, leg: Leg, trip: Trip, sequence: int) -> Leg:
    copy = Leg(trip=trip, sequence=sequence)
    for field in Leg._meta.concrete_fields:
        if field.name not in _NOT_COPIED:
            setattr(copy, field.attname, getattr(leg, field.attname))
    copy.save()
    current = None
    # Saved versions are copied as they are, never recomputed (rule 5).
    for route in Route.objects.filter(leg=leg).order_by("version"):
        new = Route.objects.create(
            leg=copy,
            version=route.version,
            geom=route.geom,
            kind=route.kind,
            waypoints=route.waypoints,
            engine=route.engine,
            engine_version=route.engine_version,
            engine_data_date=route.engine_data_date,
            attribution=route.attribution,
            sources=route.sources,
            produced_at=route.produced_at,
            created_by_id=user.pk,
            source_time_range=route.source_time_range,
            length_m=route.length_m,
            note=route.note or f"copied from route {route.pk} when its trip was split",
        )
        with connection.cursor() as cursor:
            cursor.execute(_COPY_SIMPLIFIED, [new.pk, route.pk])
        if route.pk == leg.current_route_id:
            current = new
    if current is not None:
        copy.current_route = current
        copy.save(update_fields=["current_route"])
    for override in LegParticipantOverride.objects.filter(leg=leg):
        LegParticipantOverride.objects.create(
            leg=copy, person_id=override.person_id, include=override.include, set_by_id=user.pk
        )
    return copy


def split(
    user,
    trip: Trip,
    after_leg_id: int,
    *,
    title: str,
    move_refs: Callable[[dict[int, int]], None] | None = None,
) -> tuple[Trip, Trip]:
    """Move the legs after `after_leg_id` into a new candidate (same owner, source, purpose,
    visibility and participants). `move_refs({old leg id: new leg id})` runs before the old legs
    are deleted, so a caller moves its own references (an importer's links) to the copies."""
    _check_splittable(trip)
    legs = list(Leg.objects.filter(trip=trip).order_by("sequence", "pk"))
    index = next((i for i, leg in enumerate(legs) if leg.pk == after_leg_id), None)
    if index is None:
        raise invalid("unknown leg")
    keep, moving = legs[: index + 1], legs[index + 1 :]
    if not moving:
        raise invalid("there is nothing after the last leg to split off")
    span = leg_dates(moving)
    new_trip = create_trip(
        user,
        {
            "title": title,
            "start_date": span[0] if span else trip.start_date,
            "end_date": span[1] if span else trip.end_date,
            "date_precision": trip.date_precision,
            "purpose_id": trip.purpose_id,
            "visibility": trip.visibility,
        },
        source=trip.source,
        status=Trip.Status.CANDIDATE,
    )
    moved: dict[int, int] = {}
    with guarded_write():
        for participant in TripParticipant.objects.filter(trip=trip):
            TripParticipant.objects.create(
                trip=new_trip, person_id=participant.person_id, added_by_id=user.pk
            )
        for sequence, leg in enumerate(moving, start=1):
            moved[leg.pk] = _copy_leg(user, leg, new_trip, sequence).pk
        if move_refs is not None:
            move_refs(moved)
        Leg.objects.filter(pk__in=[leg.pk for leg in moving]).delete()
        kept = leg_dates(keep)
        if kept is not None:
            trip.start_date, trip.end_date = kept
            trip.save(update_fields=["start_date", "end_date", "updated_at"])
    touch(trip)
    return trip, new_trip
