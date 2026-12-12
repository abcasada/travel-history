"""The duplicate check's heuristic (work-order item 34, D-320; travel.trips.duplicates).

Two confirmed trips look like one when their dates overlap by at least half of the shorter trip
and they share at least half of the smaller trip's people (or, when either lists nobody, have
the same owner). Only trips the caller can see take part; candidates and dismissed pairs don't.
"""

import datetime as dt

import pytest

from tests.factories import LegFactory, ParticipantFactory, TripFactory, user_with_person
from tests.helpers import as_owner
from travel.core.rls import set_context
from travel.trips import duplicates
from travel.trips.models import LegParticipantOverride, Trip

pytestmark = pytest.mark.django_db

D = dt.date(2024, 7, 1)


def trip(owner_id: int, start: int, end: int) -> Trip:
    return Trip(
        owner_id=owner_id, start_date=D + dt.timedelta(start), end_date=D + dt.timedelta(end)
    )


@pytest.mark.parametrize(
    ("a", "b", "people_a", "people_b", "expected"),
    [
        # Same days, same people: the classic double entry.
        ((1, 0, 4), (2, 0, 4), {1, 2}, {1, 2}, "people"),
        # One of them lists a subset (the other forgot the kid): still at least half.
        ((1, 0, 4), (2, 0, 4), {1, 2, 3}, {1, 2}, "people"),
        # A day trip inside a long trip with the same people: offered (dismissable).
        ((1, 0, 13), (1, 5, 5), {1}, {1}, "people"),
        # Back-to-back trips sharing one boundary day: not the same trip.
        ((1, 0, 4), (1, 4, 9), {1}, {1}, None),
        # Overlap of exactly half of the shorter trip counts; less doesn't.
        ((1, 0, 3), (1, 2, 9), {1}, {1}, "people"),
        ((1, 0, 4), (1, 3, 9), {1}, {1}, None),
        # Different people at the same time: two trips.
        ((1, 0, 4), (2, 0, 4), {1}, {2}, None),
        # One shared person out of four on the smaller trip: too few.
        ((1, 0, 4), (2, 0, 4), {1, 2, 3, 4}, {1, 5, 6, 7}, None),
        # Nobody listed on one: the same owner decides.
        ((1, 0, 4), (1, 1, 3), set(), {1}, "owner"),
        ((1, 0, 4), (2, 1, 3), set(), {1}, None),
        # No overlap at all.
        ((1, 0, 4), (1, 6, 9), {1}, {1}, None),
    ],
)
def test_reason(a, b, people_a, people_b, expected):
    assert duplicates.reason(trip(*a), trip(*b), people_a, people_b) == expected
    assert duplicates.reason(trip(*b), trip(*a), people_b, people_a) == expected


@pytest.fixture
def family(db):
    with as_owner():
        alice = user_with_person(display_name="Alice")
        bob = user_with_person(display_name="Bob")
        carol = user_with_person(display_name="Carol")
        mine = TripFactory(owner=alice, start_date=D, end_date=D + dt.timedelta(4))
        ParticipantFactory(trip=mine, person=alice.person)
        ParticipantFactory(trip=mine, person=bob.person)
        # Bob's own entry of the same holiday: he listed only himself.
        bobs = TripFactory(
            owner=bob, start_date=D + dt.timedelta(1), end_date=D + dt.timedelta(4),
            visibility="participants",
        )  # fmt: skip
        ParticipantFactory(trip=bobs, person=bob.person)
        # Carol's trip at the same time without Alice or Bob: never offered.
        carols = TripFactory(
            owner=carol, start_date=D, end_date=D + dt.timedelta(4), visibility="family"
        )
        ParticipantFactory(trip=carols, person=carol.person)
    return alice, bob, carol, mine, bobs, carols


def _as(user, fn):
    set_context(user.pk)
    try:
        return fn()
    finally:
        set_context(None)


def test_only_visible_trips_are_compared(family):
    alice, bob, _carol, mine, bobs, _carols = family
    # Bob's trip is shared with its participants only: Alice isn't on it, so she isn't offered it.
    assert _as(alice, lambda: duplicates.for_trip(alice, mine)) == []
    # Bob sees both: his own and Alice's (he's on it). Joining his into hers is his to do.
    (match,) = _as(bob, lambda: duplicates.for_trip(bob, bobs))
    assert (match.other.pk, match.reason, match.action) == (mine.pk, "people", "join")
    assert match.shared_people == [bob.person_id]
    (match,) = _as(bob, lambda: duplicates.for_trip(bob, mine))
    assert (match.other.pk, match.action) == (bobs.pk, "join_here")


def test_a_person_added_to_a_leg_counts(family):
    alice, bob, carol, mine, _bobs, carols = family
    with as_owner():
        leg = LegFactory(trip=carols, author=carol)
        LegParticipantOverride.objects.create(
            leg=leg, person=alice.person, include=True, set_by=carol
        )
        LegParticipantOverride.objects.create(
            leg=leg, person=bob.person, include=True, set_by=carol
        )
    (match,) = _as(alice, lambda: duplicates.for_trip(alice, mine))
    assert match.other.pk == carols.pk
    # Being on a leg puts Alice on Carol's trip, so she may join hers into it.
    assert match.action == "join"


def test_candidates_and_dismissed_pairs_are_left_out(family):
    _alice, bob, _carol, mine, bobs, _carols = family
    with as_owner():
        Trip.objects.filter(pk=mine.pk).update(status="candidate")
    assert _as(bob, lambda: duplicates.for_trip(bob, bobs)) == []
    with as_owner():
        Trip.objects.filter(pk=mine.pk).update(status="confirmed")
    _as(bob, lambda: duplicates.dismiss(bob, bobs, mine))
    _as(bob, lambda: duplicates.dismiss(bob, mine, bobs))  # the same pair, once
    assert _as(bob, lambda: duplicates.for_trip(bob, bobs)) == []
    assert _as(bob, lambda: duplicates.for_user(bob)) == []


def test_for_user_lists_each_pair_once_on_the_later_trip(family):
    alice, _bob, _carol, mine, _bobs, _carols = family
    with as_owner():
        again = TripFactory(owner=alice, start_date=D, end_date=D + dt.timedelta(3))
        ParticipantFactory(trip=again, person=alice.person)
    matches = _as(alice, lambda: duplicates.for_user(alice))
    (match,) = matches
    assert (match.trip.pk, match.other.pk, match.action) == (again.pk, mine.pk, "merge")
