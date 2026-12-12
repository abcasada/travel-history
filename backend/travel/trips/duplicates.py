"""The duplicate check (work-order item 34, T35, phases.md 8.3, D-320).

When a trip is made or changed (in the app, from a trip spreadsheet, by accepting a candidate in
the review queue), the same journey may already be in the app: entered twice by one person, or
once by each of two people who went. This finds such pairs among the trips the caller can see,
so the trip page and the review page can offer "merge" or "join existing trip". It only offers:
nothing is ever merged without the user's choice.

Two confirmed trips look like the same trip when
- their dates overlap by at least half of the shorter trip (whole days, both ends counted), and
- they share people: at least one, and at least half of the smaller trip's people (people = the
  trip-level participants and anyone added to a leg), or, when either trip lists nobody, they
  have the same owner.

Every query runs as the caller, under row-level security: only trips, people and dismissals the
caller may see take part.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.db import connection

from travel.core import policy

from .models import LegParticipantOverride, Trip, TripDuplicateDismissal, TripParticipant

MAX_RESULTS = 100


@dataclass
class Match:
    trip: Trip  # the trip the offer is shown on
    other: Trip  # the trip that looks like it
    overlap_days: int
    reason: str  # "people" (they share people) or "owner" (nobody listed, same owner)
    shared_people: list[int] = field(default_factory=list)
    # What the caller may do: "merge" (same owner), "join" (move `trip`, theirs, into `other`),
    # "join_here" (move `other`, theirs, into `trip`), or None (someone else must act).
    action: str | None = None


def days(trip: Trip) -> int:
    return (trip.end_date - trip.start_date).days + 1


def overlap_days(a: Trip, b: Trip) -> int:
    return max(0, (min(a.end_date, b.end_date) - max(a.start_date, b.start_date)).days + 1)


def people(trip_ids) -> dict[int, set[int]]:
    """Everyone on each trip: trip-level participants and people added to any of its legs."""
    ids = list(trip_ids)
    found: dict[int, set[int]] = {pk: set() for pk in ids}
    for trip_id, person_id in TripParticipant.objects.filter(trip_id__in=ids).values_list(
        "trip_id", "person_id"
    ):
        found[trip_id].add(person_id)
    includes = LegParticipantOverride.objects.filter(leg__trip_id__in=ids, include=True)
    for trip_id, person_id in includes.values_list("leg__trip_id", "person_id"):
        found[trip_id].add(person_id)
    return found


def reason(a: Trip, b: Trip, people_a: set[int], people_b: set[int]) -> str | None:
    """Why `a` and `b` look like one trip, or None (the heuristic in the module docstring)."""
    overlap = overlap_days(a, b)
    if overlap == 0 or overlap * 2 < min(days(a), days(b)):
        return None
    if people_a and people_b:
        shared = people_a & people_b
        if shared and len(shared) * 2 >= min(len(people_a), len(people_b)):
            return "people"
        return None
    return "owner" if a.owner_id == b.owner_id else None


def action(user, trip: Trip, other: Trip) -> str | None:
    if policy.can_merge_trips(user, trip, other):
        return "merge"
    if policy.can_join_trip(user, other, trip):
        return "join"
    if policy.can_join_trip(user, trip, other):
        return "join_here"
    return None


def _pair(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


def _dismissed(user) -> set[tuple[int, int]]:
    rows = TripDuplicateDismissal.objects.filter(owner_id=user.pk)
    return set(rows.values_list("trip_a_id", "trip_b_id"))


def _match(user, trip: Trip, other: Trip, found: dict[int, set[int]]) -> Match | None:
    why = reason(trip, other, found[trip.pk], found[other.pk])
    if why is None:
        return None
    return Match(
        trip=trip,
        other=other,
        overlap_days=overlap_days(trip, other),
        reason=why,
        shared_people=sorted(found[trip.pk] & found[other.pk]),
        action=action(user, trip, other),
    )


def for_trip(user, trip: Trip) -> list[Match]:
    """Trips that look like `trip` (which the caller can see), minus pairs they dismissed."""
    if trip.status != Trip.Status.CONFIRMED:
        return []
    others = list(
        policy.visible_trips(user)
        .filter(
            status=Trip.Status.CONFIRMED,
            start_date__lte=trip.end_date,
            end_date__gte=trip.start_date,
        )
        .exclude(pk=trip.pk)
        .order_by("start_date", "pk")[: MAX_RESULTS * 2]
    )
    found = people([trip.pk, *(o.pk for o in others)])
    dismissed = _dismissed(user)
    matches = []
    for other in others:
        if _pair(trip.pk, other.pk) in dismissed:
            continue
        match = _match(user, trip, other, found)
        if match is not None:
            matches.append(match)
    return matches[:MAX_RESULTS]


_OVERLAPPING_PAIRS = """
SELECT a.id, b.id
  FROM trips_trip a
  JOIN trips_trip b ON b.start_date <= a.end_date AND b.end_date >= a.start_date AND b.id <> a.id
 WHERE a.owner_id = %s AND a.status = 'confirmed' AND b.status = 'confirmed'
"""


def for_user(user) -> list[Match]:
    """Every pair with one of the caller's own confirmed trips, once, for the review page. A
    pair of two own trips is shown on the later-made one (the earlier one is the default to
    keep, phases.md 8.3); a pair with someone else's trip on the caller's own."""
    with connection.cursor() as cursor:  # row-level security limits `b` to visible trips
        cursor.execute(_OVERLAPPING_PAIRS, [user.pk])
        rows = cursor.fetchall()
    dismissed = _dismissed(user)
    pairs: dict[tuple[int, int], tuple[int, int]] = {}
    for own, other in rows:
        if _pair(own, other) not in dismissed:
            pairs.setdefault(_pair(own, other), (own, other))
    if not pairs:
        return []
    ids = {pk for pair in pairs for pk in pair}
    trips = {t.pk: t for t in Trip.objects.filter(pk__in=ids)}
    found = people(trips)
    matches = []
    for own_id, other_id in pairs.values():
        trip, other = trips.get(own_id), trips.get(other_id)
        if trip is None or other is None:
            continue
        if other.owner_id == user.pk and (other.created_at, other.pk) > (trip.created_at, trip.pk):
            trip, other = other, trip
        match = _match(user, trip, other, found)
        if match is not None:
            matches.append(match)
    matches.sort(key=lambda m: (m.trip.start_date, m.trip.pk, m.other.pk))
    return matches[:MAX_RESULTS]


def dismiss(user, trip: Trip, other: Trip) -> None:
    """'Not the same trip': stop offering this pair to this user."""
    first, second = _pair(trip.pk, other.pk)
    TripDuplicateDismissal.objects.get_or_create(
        owner_id=user.pk, trip_a_id=first, trip_b_id=second
    )
