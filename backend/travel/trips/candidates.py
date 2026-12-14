"""Reviewing trip candidates: confirm, reject, split, merge (trip-detection.md §11 review queue,
flights.md §12.4; D-123, D-200).

Candidates are trips with status `candidate` that an importer or trip detection guessed (the
flight grouping, `travel.trips.detected`). They are their owner's alone until confirmed (RLS
and `policy.can_view_trip`, D-200). These functions are generic over a candidate's source; the
review API (`/review/candidates`, and the flights page's `/flights/candidates`) calls them after
`policy.can_review_candidate`, and row-level security checks again.

- **confirm**: status `confirmed` and `locked` (§11: accepting confirms and locks). From then on
  no importer or detection run changes the trip; a change in its source only flags it for review
  (rule 7). The owner still edits it in the app.
- **reject**: the candidate is deleted and its fingerprint remembered, so the same guess is never
  proposed again.
- **split** and **merge**: the result is the owner's own decision. Both count as in-app edits,
  so detection leaves the parts alone (and drops detections overlapping them), and the
  fingerprints of the guesses they replace are remembered as rejected, so the unsplit or unmerged
  guess doesn't come back if the parts are later rejected.
"""

from __future__ import annotations

import datetime as dt
import zoneinfo
from collections.abc import Callable, Sequence

from django.db import connection
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange
from django.utils import timezone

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
    TripDetection,
    TripNote,
    TripParticipant,
)
from .services import TripError, create_trip, guarded_write, invalid, touch

# Leg columns copied when a leg moves to another trip (its id, trip, sequence, stops and
# current route are set anew).
_NOT_COPIED = {
    "id",
    "trip",
    "sequence",
    "current_route",
    "origin_stop",
    "destination_stop",
    "created_at",
    "updated_at",
}
_STOP_NOT_COPIED = {"id", "trip", "leg", "created_at"}

_COPY_SIMPLIFIED = """
INSERT INTO trips_routesimplified (route_id, zoom, geom)
SELECT %s, zoom, geom FROM trips_routesimplified WHERE route_id = %s
"""

_WHY = {
    "split": "when its trip was split",
    "merged": "when its trip was merged into another",
    "absorbed": "when trip detection took its flight into a detected trip",
    "added": "when its detected trip was added to a trip of yours",
}


def confirm(trip: Trip) -> Trip:
    """The candidate becomes a confirmed, locked trip. A candidate still private as it was made
    takes the visibility a new trip would get (the purpose's default, else participants), so
    confirming shares it as any trip of the owner is shared; one whose visibility the owner
    already chose keeps it."""
    from .detected import after_confirm

    trip.status = Trip.Status.CONFIRMED
    trip.locked = True
    if trip.visibility == Visibility.PRIVATE and trip.source != Trip.Source.MANUAL:
        trip.visibility = (
            trip.purpose.default_visibility if trip.purpose else Visibility.PARTICIPANTS
        )
        if trip.visibility == Visibility.PUBLIC:  # only the sharing settings publish (D-420)
            trip.visibility = Visibility.PARTICIPANTS
    trip.edited_in_app_at = timezone.now()
    with guarded_write():
        trip.save()
    after_confirm(trip)
    return trip


def _time_range(trip: Trip) -> DateTimeTZRange:
    detection = TripDetection.objects.filter(trip=trip).first()
    if detection is not None:
        return detection.time_range
    start = dt.datetime.combine(trip.start_date, dt.time.min, dt.UTC)
    end = dt.datetime.combine(trip.end_date, dt.time.max, dt.UTC)
    return DateTimeTZRange(start, end, "[]")


def remember_rejected(user, fingerprint: str, time_range: DateTimeTZRange) -> None:
    if fingerprint:
        RejectedCandidate.objects.get_or_create(
            owner_id=user.pk, fingerprint=fingerprint, defaults={"time_range": time_range}
        )


def reject(user, trip: Trip) -> None:
    """Delete the candidate and remember its fingerprint so the same guess doesn't come back.
    Importers' links to its legs become empty (DB set-null), which keeps their records out of
    later groupings (rule 7). Places detection made for its stops go too once nothing else
    uses them (D-250)."""
    from .detected import drop_unused_places

    places = list(Stop.objects.filter(trip=trip).values_list("place_id", flat=True))
    with guarded_write():
        remember_rejected(user, trip.detection_fingerprint, _time_range(trip))
        deleted, _ = Trip.objects.filter(pk=trip.pk).delete()
    if not deleted:
        raise TripError(403, "not allowed")
    if places:
        drop_unused_places(user.pk, sorted(set(places)))


def _local_date(when: dt.datetime | None, zone: str) -> dt.date | None:
    if when is None:
        return None
    try:
        return when.astimezone(zoneinfo.ZoneInfo(zone) if zone else dt.UTC).date()
    except zoneinfo.ZoneInfoNotFoundError:
        return when.astimezone(dt.UTC).date()


def leg_dates(legs: list[Leg], stops: Sequence[Stop] = ()) -> tuple[dt.date, dt.date] | None:
    days = [
        day
        for leg in legs
        for day in (_local_date(leg.start_utc, leg.start_tz), _local_date(leg.end_utc, leg.end_tz))
        if day is not None
    ] + [
        day
        for stop in stops
        for day in (_local_date(stop.arrive_utc, stop.tz), _local_date(stop.depart_utc, stop.tz))
        if day is not None
    ]
    return (min(days), max(days)) if days else None


def _check_movable(trip: Trip) -> None:
    """Splitting and merging copy legs and stops; anyone else's contributions (notes, photos,
    tracks, contributed legs) would need their authors' say, so such trips are refused."""
    others = (
        Leg.objects.filter(trip=trip, is_contribution=True).exists()
        or TripNote.objects.filter(trip=trip).exists()
        or Media.objects.filter(trip=trip).exists()
        or TrackContribution.objects.filter(trip=trip).exists()
    )
    if others:
        raise invalid("only a candidate made of legs and stops can be split or merged here")


def _copy_stop(stop: Stop, trip: Trip) -> Stop:
    copy = Stop(trip=trip)
    for field in Stop._meta.concrete_fields:
        if field.name not in _STOP_NOT_COPIED:
            setattr(copy, field.attname, getattr(stop, field.attname))
    copy.save()
    return copy


def _copy_leg(
    user,
    leg: Leg,
    trip: Trip,
    sequence: int,
    *,
    why: str = "split",
    stops: dict[int, int] | None = None,
) -> Leg:
    """Copy a leg into another trip with its route versions as they are (never recomputed, rule
    5) and its participant overrides; `stops` maps the old trip's stop ids to the new trip's."""
    stops = stops or {}
    copy = Leg(trip=trip, sequence=sequence)
    for field in Leg._meta.concrete_fields:
        if field.name not in _NOT_COPIED:
            setattr(copy, field.attname, getattr(leg, field.attname))
    copy.origin_stop_id = stops.get(leg.origin_stop_id)
    copy.destination_stop_id = stops.get(leg.destination_stop_id)
    copy.save()
    current = None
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
            note=route.note or f"copied from route {route.pk} {_WHY.get(why, why)}",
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


def move_flight_links(owner_id: int, moved: dict[int, int]) -> None:
    """Flight records follow their legs to the copies (D-123)."""
    from travel.flights.models import FlightLink

    for old, new in moved.items():
        FlightLink.objects.filter(owner_id=owner_id, leg_id=old).update(leg_id=new)


def _part_range(legs: list[Leg], stops: list[Stop]) -> tuple[dt.datetime, dt.datetime] | None:
    moments = [t for leg in legs for t in (leg.start_utc, leg.end_utc) if t is not None] + [
        t for stop in stops for t in (stop.arrive_utc, stop.depart_utc) if t is not None
    ]
    return (min(moments), max(moments)) if moments else None


def _redate(trip: Trip) -> None:
    span = leg_dates(list(Leg.objects.filter(trip=trip)), list(Stop.objects.filter(trip=trip)))
    if span is not None and span != (trip.start_date, trip.end_date):
        trip.start_date, trip.end_date = span
        trip.save(update_fields=["start_date", "end_date", "updated_at"])


def _redetect(user, trip: Trip, template: TripDetection | None, note: dict) -> None:
    """Keep a detected part's evidence in step with what it now holds: its own time range,
    fingerprint and source hash (so a later run flags it only for a real change)."""
    from travel.history import trip_detection as detection

    from .detected import source_hash

    if template is None:
        return
    span = _part_range(list(Leg.objects.filter(trip=trip)), list(Stop.objects.filter(trip=trip)))
    if span is None:
        TripDetection.objects.filter(trip=trip).delete()
        return
    mark = detection.fingerprint(user.pk, span[0].timestamp(), span[1].timestamp())
    values = {
        "owner_id": user.pk,
        "kind": template.kind,
        "fingerprint": mark,
        "time_range": DateTimeTZRange(span[0], span[1], "[]"),
        "content_hash": "",
        "source_hash": source_hash(user.pk, span[0], span[1]),
        "flagged_source_hash": "",
        "algorithm": template.algorithm,
        "evidence": {**template.evidence, **note},
        "run_id": template.run_id,
    }
    TripDetection.objects.update_or_create(trip=trip, defaults=values)
    Trip.objects.filter(pk=trip.pk).update(detection_fingerprint=mark)
    trip.detection_fingerprint = mark


def split(
    user,
    trip: Trip,
    after_leg_id: int,
    *,
    title: str,
    move_refs: Callable[[dict[int, int]], None] | None = None,
) -> tuple[Trip, Trip]:
    """Move the legs after `after_leg_id` (and the stops only they use, or that come after the
    split) into a new candidate with the same owner, source, purpose, visibility and
    participants. A stop at the split point is in both. Flight links follow their legs;
    `move_refs({old leg id: new leg id})` moves a caller's other references before the old legs
    are deleted."""
    _check_movable(trip)
    legs = list(Leg.objects.filter(trip=trip).order_by("sequence", "pk"))
    index = next((i for i, leg in enumerate(legs) if leg.pk == after_leg_id), None)
    if index is None:
        raise invalid("unknown leg")
    keep, moving = legs[: index + 1], legs[index + 1 :]
    if not moving:
        raise invalid("there is nothing after the last leg to split off")
    boundary = moving[0].start_utc
    keep_ids = {leg.pk for leg in keep}
    moving_ids = {leg.pk for leg in moving}
    kept_refs = {s for leg in keep for s in (leg.origin_stop_id, leg.destination_stop_id) if s}
    moving_refs = {s for leg in moving for s in (leg.origin_stop_id, leg.destination_stop_id) if s}
    to_copy: list[Stop] = []  # (and delete when only the moving part uses them)
    only_moving: set[int] = set()
    for stop in Stop.objects.filter(trip=trip).order_by("arrive_utc", "pk"):
        in_keep = stop.leg_id in keep_ids or stop.pk in kept_refs
        in_moving = stop.leg_id in moving_ids or stop.pk in moving_refs
        if not in_keep and not in_moving:
            when = stop.arrive_utc or stop.depart_utc
            in_moving = boundary is not None and when is not None and when >= boundary
            in_keep = not in_moving
        if in_moving:
            to_copy.append(stop)
            if not in_keep:
                only_moving.add(stop.pk)
    span = leg_dates(moving, to_copy)
    template = TripDetection.objects.filter(trip=trip).first()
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
        stop_map = {stop.pk: _copy_stop(stop, new_trip).pk for stop in to_copy}
        for sequence, leg in enumerate(moving, start=1):
            moved[leg.pk] = _copy_leg(user, leg, new_trip, sequence, stops=stop_map).pk
        for stop in to_copy:
            if stop.leg_id in moved:
                Stop.objects.filter(pk=stop_map[stop.pk]).update(leg_id=moved[stop.leg_id])
        move_flight_links(user.pk, moved)
        if move_refs is not None:
            move_refs(moved)
        Leg.objects.filter(pk__in=list(moved)).delete()
        Stop.objects.filter(pk__in=list(only_moving)).delete()
        if template is not None:
            remember_rejected(user, template.fingerprint, template.time_range)
        _redate(trip)
        _redetect(user, trip, template, {"split": True})
        _redetect(user, new_trip, template, {"split": True})
    touch(trip)
    return trip, new_trip


def merge(user, first: Trip, second: Trip) -> Trip:
    """Merge two of the owner's candidates into the earlier one (it keeps its id, title and
    purpose): the later one's stops, legs (after the earlier one's), participants and flight
    links move over and it is deleted. Sources that differ make the result `merged`."""
    if (second.start_date, second.pk) < (first.start_date, first.pk):
        first, second = second, first
    _check_movable(first)
    _check_movable(second)
    templates = {d.trip_id: d for d in TripDetection.objects.filter(trip__in=[first, second])}
    with guarded_write():
        offset = (
            Leg.objects.filter(trip=first).order_by("-sequence").values_list("sequence", flat=True)
        ).first() or 0
        second_stops = list(Stop.objects.filter(trip=second).order_by("arrive_utc", "pk"))
        stop_map = {stop.pk: _copy_stop(stop, first).pk for stop in second_stops}
        moved: dict[int, int] = {}
        second_legs = list(Leg.objects.filter(trip=second).order_by("sequence", "pk"))
        for k, leg in enumerate(second_legs, start=1):
            moved[leg.pk] = _copy_leg(user, leg, first, offset + k, why="merged", stops=stop_map).pk
        for stop in second_stops:
            if stop.leg_id in moved:
                Stop.objects.filter(pk=stop_map[stop.pk]).update(leg_id=moved[stop.leg_id])
        people = set(TripParticipant.objects.filter(trip=first).values_list("person_id", flat=True))
        for participant in TripParticipant.objects.filter(trip=second):
            if participant.person_id not in people:
                TripParticipant.objects.create(
                    trip=first, person_id=participant.person_id, added_by_id=user.pk
                )
        move_flight_links(user.pk, moved)
        for template in templates.values():
            remember_rejected(user, template.fingerprint, template.time_range)
        remember_rejected(user, second.detection_fingerprint, _time_range(second))
        if first.source != second.source:
            first.source = Trip.Source.MERGED
            first.save(update_fields=["source", "updated_at"])
        deleted, _ = Trip.objects.filter(pk=second.pk).delete()
        if not deleted:
            raise TripError(403, "not allowed")
        _redate(first)
        template = templates.get(first.pk) or templates.get(second.pk)
        _redetect(user, first, template, {"merged": True})
    touch(first)
    first.refresh_from_db()
    return first


def suggested_hosts(trip: Trip) -> list[int]:
    """The confirmed trips a detected candidate is offered to (it overlaps them, D-250)."""
    detection = TripDetection.objects.filter(trip=trip).first()
    if detection is None:
        return []
    return [int(pk) for pk in detection.evidence.get("suggested_for", [])]


def attach(user, candidate: Trip, target: Trip) -> Trip:
    """Add a detected candidate's legs and stops to the confirmed trip it was suggested for
    (D-250): the owner's explicit choice, never automatic (rule 7). The target's own legs,
    stops and details stay as they are; the new legs follow its last one, and its dates only
    widen. The candidate is deleted and its fingerprint remembered, so it isn't offered
    again."""
    if target.pk not in suggested_hosts(candidate):
        raise invalid("this candidate isn't suggested for that trip")
    _check_movable(candidate)
    with guarded_write():
        offset = (
            Leg.objects.filter(trip=target).order_by("-sequence").values_list("sequence", flat=True)
        ).first() or 0
        stops = list(Stop.objects.filter(trip=candidate).order_by("arrive_utc", "pk"))
        stop_map = {stop.pk: _copy_stop(stop, target).pk for stop in stops}
        moved: dict[int, int] = {}
        legs = list(Leg.objects.filter(trip=candidate).order_by("sequence", "pk"))
        for k, leg in enumerate(legs, start=1):
            moved[leg.pk] = _copy_leg(user, leg, target, offset + k, why="added", stops=stop_map).pk
        for stop in stops:
            if stop.leg_id in moved:
                Stop.objects.filter(pk=stop_map[stop.pk]).update(leg_id=moved[stop.leg_id])
        people = set(
            TripParticipant.objects.filter(trip=target).values_list("person_id", flat=True)
        )
        for participant in TripParticipant.objects.filter(trip=candidate):
            if participant.person_id not in people:
                TripParticipant.objects.create(
                    trip=target, person_id=participant.person_id, added_by_id=user.pk
                )
        move_flight_links(user.pk, moved)
        remember_rejected(user, candidate.detection_fingerprint, _time_range(candidate))
        deleted, _ = Trip.objects.filter(pk=candidate.pk).delete()
        if not deleted:
            raise TripError(403, "not allowed")
        span = leg_dates(legs, stops)
        if span is not None:
            first, last = min(span[0], target.start_date), max(span[1], target.end_date)
            if (first, last) != (target.start_date, target.end_date):
                target.start_date, target.end_date = first, last
                target.save(update_fields=["start_date", "end_date", "updated_at"])
    touch(target)
    target.refresh_from_db()
    return target
