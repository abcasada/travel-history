"""The trip's permissions block (work-order item 33, D-300) for every actor of the synthetic family
(tests/permissions/conftest.py), and the rule it brought to light: Viewers are read-only on trips
they own too.

1. `access` in the trip list and the trip detail is `policy.trip_access`, and each flag is the
   policy function the endpoints ask (so the UI shows exactly what the API allows).
2. A Viewer who owns a trip (made as a Member before) can't edit, re-cover or delete it, nor
   delete what a removed participant left on it: as `travel_app` (trips 0013), through the
   policy and through the API. The Admin still edits it.
"""

import pytest
from django.contrib.auth.models import AnonymousUser
from django.db import connection

from tests.factories import TripFactory
from tests.helpers import as_owner
from tests.permissions.test_matrix import deletes, updates
from tests.permissions.test_trips_api import API, as_actor, call
from travel.core import policy
from travel.core.rls import set_context
from travel.media.models import Media
from travel.trips.models import Trip, TripNote

pytestmark = pytest.mark.django_db

T, F = True, False
FLAGS = (
    "edit",
    "delete",
    "contribute",
    "add_leg",
    "edit_people",
    "edit_stops",
    "reorder_legs",
    "set_cover",
    "set_my_legs",
    "review_flags",
    "merge",
    "join",
    "transfer",
    "share",
    "read_only",
)


def block(*values, reassign=False):
    """`reassign` (item 47, D-500) is the Admin's alone, so it is false unless given."""
    return {**dict(zip(FLAGS, values, strict=True)), "reassign": reassign}


# Alice's family trip: alice owns it; bob (Member) and victor (Viewer) are on it; carol (Member)
# and the Admin are not.
FAMILY_TRIP = {
    "alice": block(T, T, T, "core", T, T, T, T, T, T, T, F, T, T, None),
    "bob": block(F, F, T, "contribution", F, F, F, F, T, F, F, T, F, F, None),
    "admin": block(T, F, F, "core", T, T, T, T, T, F, T, F, F, F, "not_on_trip", reassign=T),
    "carol": block(F, F, F, None, F, F, F, F, F, F, F, F, F, F, "not_on_trip"),
    "victor": block(F, F, F, None, F, F, F, F, F, F, F, F, F, F, "viewer"),
}


@pytest.mark.parametrize("actor", sorted(FAMILY_TRIP))
def test_family_trip_access_per_actor(client, scenario, actor):
    f = scenario
    body = call(as_actor(client, f, actor), "GET", f"{API}/trips/{f.trips['family'].pk}").json()
    assert body["access"] == FAMILY_TRIP[actor]


def _user(f, actor):
    user = getattr(f, actor)
    with as_owner():
        user.refresh_from_db()
    return user


def _policy_flags(user, trip) -> dict:
    """Each flag from the policy function its endpoint asks."""
    from travel.trips.models import Leg

    legs = list(Leg.objects.filter(trip=trip))
    own = user.person if user.person_id else None
    if own is not None and legs:
        my_legs = all(policy.can_set_leg_participation(user, leg, own) for leg in legs)
    else:
        my_legs = policy.can_set_own_leg_participation(user, trip)
    return {
        "edit": policy.can_edit_trip_core(user, trip),
        "delete": policy.can_delete_trip(user, trip),
        "contribute": policy.can_contribute(user, trip),
        "add_leg": policy.new_leg_kind(user, trip),
        "edit_people": policy.can_remove_participant(user, trip),
        "edit_stops": policy.can_edit_stops(user, trip),
        "reorder_legs": policy.can_reorder_legs(user, trip),
        "set_cover": policy.can_set_trip_cover(user, trip),
        "set_my_legs": my_legs,
        "review_flags": policy.can_resolve_review_flag(user, trip),
        "merge": policy.can_merge_trip(user, trip),
        "join": policy.can_join_into(user, trip),
        "transfer": policy.can_offer_trip(user, trip),
        "reassign": policy.can_reassign_trip(user, trip),
        "share": policy.can_share_trip(user, trip),
    }


@pytest.mark.parametrize("actor", ["admin", "alice", "bob", "carol", "victor"])
def test_list_and_detail_blocks_are_the_policy(client, scenario, actor):
    f = scenario
    as_actor(client, f, actor)
    listed = call(client, "GET", f"{API}/trips").json()["items"]
    assert listed
    user = _user(f, actor)
    for item in listed:
        detail = call(client, "GET", f"{API}/trips/{item['id']}").json()
        assert item["access"] == detail["access"], item["title"]
        trip = Trip.objects.get(pk=item["id"])
        assert detail["access"] == policy.trip_access(user, trip)
        expected = _policy_flags(user, trip)
        assert {k: v for k, v in detail["access"].items() if k != "read_only"} == expected
        assert (detail["access"]["read_only"] is None) is detail["access"]["contribute"]


def test_bulk_edit_answer_carries_the_same_block(client, scenario):
    f = scenario
    ids = [f.trips["family"].pk, f.trips["participants"].pk]
    body = call(as_actor(client, f, "bob"), "POST", f"{API}/trips/bulk", {"trip_ids": ids}).json()
    for item in body["items"]:
        detail = call(client, "GET", f"{API}/trips/{item['id']}").json()
        assert item["access"] == detail["access"]


# --- Viewers are read-only on their own trips (D-300) -------------------------------------------


@pytest.fixture
def victors_trip(scenario):
    """A family trip victor made while he was a Member, with a note bob left on it before he
    was taken off it (so it counts as a removed participant's contribution, Q-16)."""
    f = scenario
    with as_owner():
        trip = TripFactory(owner=f.victor, visibility="family")
        note = TripNote.objects.create(trip=trip, author=f.bob, body="Bob's leftover note")
        photo = Media.objects.create(trip=trip, author=f.victor, display_path="x/victor.webp")
    return trip, note, photo


def _sql(actor, probe):
    set_context(actor.pk)
    try:
        return probe()
    finally:
        set_context(None)


def _can_edit_core_sql(trip) -> bool:
    with connection.cursor() as cursor:
        cursor.execute("SELECT app.can_edit_trip_core(%s)", [trip.pk])
        return cursor.fetchone()[0]


@pytest.mark.parametrize(
    ("actor", "edit", "delete", "left_note"),
    [("victor", F, F, F), ("admin", T, F, F), ("alice", F, F, F), ("bob", F, F, F)],
)
def test_viewer_owned_trip_in_sql_and_policy(
    scenario, victors_trip, actor, edit, delete, left_note
):
    f = scenario
    trip, note, _photo = victors_trip
    user = getattr(f, actor)
    assert _sql(user, lambda: _can_edit_core_sql(trip)) is edit
    assert _sql(user, lambda: updates(Trip, trip.pk, title="Changed")) is edit
    assert _sql(user, lambda: deletes(Trip, trip.pk)) is delete
    assert _sql(user, lambda: deletes(TripNote, note.pk)) is left_note
    user = _user(f, actor)
    set_context(user.pk)
    assert policy.can_edit_trip_core(user, trip) is edit
    assert policy.can_delete_trip(user, trip) is delete
    assert policy.can_delete_contribution(user, note) is left_note
    set_context(None)


def test_a_member_owner_still_deletes_a_left_contribution(scenario, victors_trip):
    """The same trip owned by a Member: Q-16 still lets the owner delete Bob's leftover note."""
    f = scenario
    trip, note, _photo = victors_trip
    with as_owner():
        Trip.objects.filter(pk=trip.pk).update(owner=f.carol)
    assert _sql(f.carol, lambda: deletes(TripNote, note.pk)) is True
    assert _sql(f.carol, lambda: updates(Trip, trip.pk, title="Changed")) is True


@pytest.mark.parametrize(
    ("method", "suffix", "body", "victor", "admin"),
    [
        ("GET", "", None, 200, 200),
        ("PATCH", "", {"title": "Changed"}, 403, 200),
        ("DELETE", "", None, 403, 403),
        ("PUT", "/cover", {"media_id": None}, 403, 200),
        ("POST", "/notes", {"body": "A note"}, 403, 403),
        ("POST", "/stops", {"kind": "destination", "place": {"lon": 1.0, "lat": 2.0}}, 403, 201),
    ],
)
def test_viewer_owned_trip_through_the_api(
    client, scenario, victors_trip, method, suffix, body, victor, admin
):
    f = scenario
    trip = victors_trip[0]
    path = f"{API}/trips/{trip.pk}{suffix}"
    assert call(as_actor(client, f, "victor"), method, path, body).status_code == victor
    client.logout()
    assert call(as_actor(client, f, "admin"), method, path, body).status_code == admin


def test_viewer_owned_trip_access_block(client, scenario, victors_trip):
    f = scenario
    trip = victors_trip[0]
    body = call(as_actor(client, f, "victor"), "GET", f"{API}/trips/{trip.pk}").json()
    assert body["is_owner"] is True
    # Frozen, but still the Viewer's to hand on (item 35, D-360); not to share (D-420).
    assert body["access"] == block(F, F, F, None, F, F, F, F, F, F, F, F, T, F, "viewer")


def test_anonymous_gets_no_access(scenario):
    f = scenario
    access = policy.trip_access(AnonymousUser(), f.trips["family"])
    assert not any(v for k, v in access.items() if k != "read_only")
