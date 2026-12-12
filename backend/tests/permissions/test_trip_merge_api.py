"""Duplicate trips: merge, join and the duplicate offers for every actor of the synthetic family
(work-order item 34, D-320; permissions.md §6.3 rows "Merge duplicate trips", "Join an existing
trip", "Possible duplicates"), through the API and as `travel_app` in SQL.

- Merge: two trips of one owner, by someone who may edit both (alice; the Admin on trips she
  sees). Never a participant, another Member, a Viewer or a signed-out caller.
- Join: only the owner of the trip that moves, into a trip they are on (bob into alice's family
  trip).
- The SQL functions refuse whoever the policy refuses, whatever the API does; the lock helper
  isn't callable at all; dismissals are own-only.
"""

import pytest
from django.db import DatabaseError, connection, transaction

from tests.factories import ParticipantFactory, TripFactory
from tests.helpers import as_owner
from tests.permissions.test_matrix import _rolled_back
from tests.permissions.test_trips_api import ACTORS, API, as_actor, call
from travel.core import policy
from travel.core.rls import set_context
from travel.trips.models import Trip, TripDuplicateDismissal

pytestmark = pytest.mark.django_db


def _ids(f, survivor: str, other: str) -> tuple[int, int]:
    return f.trips[survivor].pk, f.trips[other].pk


def _preview(client, survivor_id, other_id):
    return call(
        client, "GET", f"{API}/trips/merge/preview?survivor_id={survivor_id}&other_id={other_id}"
    )


@pytest.fixture
def bobs_trip(scenario):
    """Bob's own family-visible trip of the same days as alice's trips (TripFactory's dates)."""
    f = scenario
    with as_owner():
        trip = TripFactory(owner=f.bob, title="Bob's synthetic trip", visibility="family")
        ParticipantFactory(trip=trip, person=f.bob.person, added_by=f.bob)
    return trip


# --- Merge -------------------------------------------------------------------------------------

# (survivor, other) -> expected POST /trips/merge status per actor in ACTORS order
MERGE_CASES = {
    ("family", "public"): (200, 200, 403, 403, 403, 401, 401),
    ("participants", "family"): (404, 200, 403, 404, 403, 401, 401),
    ("family", "private"): (404, 200, 404, 404, 403, 401, 401),
}


@pytest.mark.parametrize("pair", list(MERGE_CASES))
@pytest.mark.parametrize("actor", ACTORS)
def test_merge_per_actor(client, scenario, pair, actor):
    f = scenario
    survivor_id, other_id = _ids(f, *pair)
    expected = MERGE_CASES[pair][ACTORS.index(actor)]
    as_actor(client, f, actor)
    preview = _preview(client, survivor_id, other_id)
    seen = preview.json()["seen"] if preview.status_code == 200 else "x"
    if preview.status_code == 200:
        assert preview.json()["allowed"] is (expected == 200)
    body = {"survivor_id": survivor_id, "other_id": other_id, "seen": seen}
    response = call(client, "POST", f"{API}/trips/merge", body)
    assert response.status_code == expected, response.content[:300]
    with as_owner():
        assert Trip.objects.filter(pk=other_id).exists() is (expected != 200)


def test_merge_refuses_two_owners_trips_even_for_the_admin(client, scenario, bobs_trip):
    """The Admin edits both, but merging would take Bob's trip from him (D-17): join instead."""
    f = scenario
    as_actor(client, f, "admin")
    body = _preview(client, f.trips["family"].pk, bobs_trip.pk).json()
    assert (body["kind"], body["allowed"]) == ("join", False)
    response = call(
        client,
        "POST",
        f"{API}/trips/merge",
        {"survivor_id": f.trips["family"].pk, "other_id": bobs_trip.pk, "seen": body["seen"]},
    )
    assert response.status_code == 403


# --- Join --------------------------------------------------------------------------------------

JOIN_EXPECTED = dict(zip(ACTORS, (403, 403, 200, 403, 403, 401, 401), strict=True))


@pytest.mark.parametrize("actor", ACTORS)
def test_join_per_actor(client, scenario, bobs_trip, actor):
    f = scenario
    survivor = f.trips["family"]
    as_actor(client, f, actor)
    preview = _preview(client, survivor.pk, bobs_trip.pk)
    seen = preview.json()["seen"] if preview.status_code == 200 else "x"
    response = call(
        client,
        "POST",
        f"{API}/trips/{survivor.pk}/join",
        {"from_trip_id": bobs_trip.pk, "seen": seen},
    )
    assert response.status_code == JOIN_EXPECTED[actor], response.content[:300]


def test_join_needs_to_be_on_the_trip(client, scenario):
    """Carol owns a trip too but isn't on alice's family trip: she can't put hers into it."""
    f = scenario
    with as_owner():
        carols = TripFactory(owner=f.carol, visibility="family")
    as_actor(client, f, "carol")
    body = _preview(client, f.trips["family"].pk, carols.pk).json()
    assert body["allowed"] is False
    assert "Ask Alice to add you" in body["refusal"]
    response = call(
        client,
        "POST",
        f"{API}/trips/{f.trips['family'].pk}/join",
        {"from_trip_id": carols.pk, "seen": body["seen"]},
    )
    assert response.status_code == 403


# --- Offers and dismissals ---------------------------------------------------------------------

READS = {
    "list": (lambda f: f"{API}/trips/duplicates", (200, 200, 200, 200, 403, 401, 401)),
    "trip:family": (
        lambda f: f"{API}/trips/{f.trips['family'].pk}/duplicates",
        (200, 200, 200, 200, 403, 401, 401),
    ),
    "trip:participants": (
        lambda f: f"{API}/trips/{f.trips['participants'].pk}/duplicates",
        (404, 200, 200, 404, 403, 401, 401),
    ),
}


@pytest.mark.parametrize("name", list(READS))
@pytest.mark.parametrize("actor", ACTORS)
def test_duplicate_reads_per_actor(client, scenario, name, actor):
    f = scenario
    path, expected = READS[name]
    response = call(as_actor(client, f, actor), "GET", path(f))
    assert response.status_code == expected[ACTORS.index(actor)]


def test_alice_is_offered_her_overlapping_trips(client, scenario):
    """Alice's trips share bob and the same days: each pair is one offer, a merge."""
    f = scenario
    body = call(as_actor(client, f, "alice"), "GET", f"{API}/trips/duplicates").json()
    pairs = {frozenset((m["trip"]["id"], m["other"]["id"])) for m in body}
    trips = [f.trips[v].pk for v in ("private", "participants", "family", "public")]
    assert pairs == {frozenset((a, b)) for a in trips for b in trips if a < b}
    assert {m["action"] for m in body} == {"merge"}
    for match in body:
        assert match["trip"]["created_at"] >= match["other"]["created_at"]


DISMISS_EXPECTED = dict(zip(ACTORS, (204, 204, 204, 204, 403, 401, 401), strict=True))


@pytest.mark.parametrize("actor", ACTORS)
def test_dismiss_per_actor(client, scenario, actor):
    f = scenario
    family, public = f.trips["family"].pk, f.trips["public"].pk
    path = f"{API}/trips/{public}/duplicates/{family}/dismiss"
    response = call(as_actor(client, f, actor), "POST", path)
    assert response.status_code == DISMISS_EXPECTED[actor]
    if response.status_code == 204:
        offers = call(client, "GET", f"{API}/trips/{family}/duplicates").json()
        assert public not in {m["other"]["id"] for m in offers}


def test_dismissing_an_invisible_trip_is_not_found(client, scenario):
    f = scenario
    path = f"{API}/trips/{f.trips['family'].pk}/duplicates/{f.admin_private_trip.pk}/dismiss"
    assert call(as_actor(client, f, "alice"), "POST", path).status_code == 404


# --- SQL as travel_app --------------------------------------------------------------------------


def _as(user, sql, params):
    set_context(user.pk)
    try:
        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            return cursor.fetchone()[0]
    finally:
        set_context(None)


def _raises(user, sql, params) -> str:
    set_context(user.pk)
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(sql, params)
    except DatabaseError as error:
        return getattr(error.__cause__, "sqlstate", "")
    finally:
        set_context(None)
    return ""


# (actor, can merge family+public, can join bob's trip into family)
SQL_RULES = [
    ("admin", True, False),
    ("alice", True, False),
    ("bob", False, True),
    ("carol", False, False),
    ("victor", False, False),
    ("ivan", False, False),
]


@pytest.mark.parametrize(("actor", "merge", "join"), SQL_RULES)
def test_sql_rules_agree_with_the_policy(scenario, bobs_trip, actor, merge, join):
    f = scenario
    user = getattr(f, actor)
    family, public = f.trips["family"], f.trips["public"]
    assert _as(user, "SELECT app.can_merge_trips(%s, %s)", [family.pk, public.pk]) is merge
    assert _as(user, "SELECT app.can_join_trip(%s, %s)", [family.pk, bobs_trip.pk]) is join
    with as_owner():
        user.refresh_from_db()
    set_context(user.pk)
    try:
        assert policy.can_merge_trips(user, family, public) is merge
        assert policy.can_join_trip(user, family, bobs_trip) is join
    finally:
        set_context(None)


@pytest.mark.parametrize("actor", ["bob", "carol", "victor", "ivan"])
def test_the_merge_function_refuses_whoever_the_rule_refuses(scenario, actor):
    f = scenario
    user = getattr(f, actor)
    state = _raises(
        user, "SELECT app.merge_trips(%s, %s)", [f.trips["family"].pk, f.trips["public"].pk]
    )
    assert state == "42501"
    with as_owner():
        assert Trip.objects.filter(pk=f.trips["public"].pk).exists()


@pytest.mark.parametrize("actor", ["alice", "admin", "carol", "victor"])
def test_the_join_function_refuses_whoever_the_rule_refuses(scenario, bobs_trip, actor):
    f = scenario
    state = _raises(
        getattr(f, actor), "SELECT app.join_trip(%s, %s)", [f.trips["family"].pk, bobs_trip.pk]
    )
    assert state == "42501"


@pytest.mark.parametrize(("actor", "state"), [("carol", "42501"), ("alice", "")])
def test_the_lock_helper_locks_only_for_someone_who_may_merge(scenario, actor, state):
    f = scenario
    pair = [f.trips["family"].pk, f.trips["public"].pk]
    assert _raises(getattr(f, actor), "SELECT app.lock_trips_for_merge(%s, %s)", pair) == state


def test_dismissals_are_own_only(scenario):
    f = scenario
    family, public = sorted((f.trips["family"].pk, f.trips["public"].pk))

    def insert(user, owner, a, b):
        set_context(user.pk)
        try:
            return _rolled_back(
                lambda: TripDuplicateDismissal.objects.create(
                    owner_id=owner.pk, trip_a_id=a, trip_b_id=b
                )
            )
        finally:
            set_context(None)

    assert insert(f.alice, f.alice, family, public)
    assert not insert(f.alice, f.bob, family, public)  # someone else's row
    assert not insert(f.victor, f.victor, family, public)  # Viewers act on nothing
    hidden = sorted((family, f.admin_private_trip.pk))
    assert not insert(f.alice, f.alice, *hidden)  # a trip she can't see
    with as_owner():
        row = TripDuplicateDismissal.objects.create(
            owner_id=f.alice.pk, trip_a_id=family, trip_b_id=public
        )
    for actor, sees in (("alice", True), ("bob", False), ("admin", False)):
        set_context(getattr(f, actor).pk)
        try:
            assert TripDuplicateDismissal.objects.filter(pk=row.pk).exists() is sees
        finally:
            set_context(None)
