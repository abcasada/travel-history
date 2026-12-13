"""The "Match to roads" action (work-order item 24, D-270): `POST /legs/{id}/routes/match` and
`GET` of its state, for every actor. Only the leg's points owner may ask (the trip owner for a
core leg, the author for a contributed one): the match reads their raw history. The SQL/RLS
side is the matrix rows `request_map_match_*`, `view_alice_map_match` and
`update_alice_map_match` in test_matrix.py."""

import pytest
from django.utils import timezone

from tests.factories import LegFactory
from tests.helpers import as_owner
from tests.permissions.test_trips_api import API, call, login
from travel.trips.models import Leg, MapMatch, Route

pytestmark = pytest.mark.django_db(databases=["default", "ratelimit"])


def match(client, leg_id, method="POST"):
    return call(client, method, f"{API}/legs/{leg_id}/routes/match")


@pytest.mark.parametrize(
    ("actor", "core", "bobs"),
    [
        ("admin", 403, 403),
        ("alice", 202, 403),
        ("bob", 403, 202),
        ("carol", 403, 403),
        ("victor", 403, 403),
        ("ivan", 401, 401),
        ("anon", 401, 401),
    ],
)
def test_who_may_match_a_leg_to_roads(client, scenario, actor, core, bobs):
    f = scenario
    if actor != "anon":
        login(client, getattr(f, actor))
    response = match(client, f.core_leg.pk)
    assert response.status_code == core
    assert match(client, f.bob_leg.pk).status_code == bobs
    if core == 202:
        body = response.json()
        assert body["can_request"] and body["latest"]["status"] == "queued"
        assert body["latest"]["trigger"] == "manual"


@pytest.mark.parametrize(
    ("actor", "can", "sees_attempt"),
    [
        ("admin", False, False),
        ("alice", True, True),
        ("bob", False, False),
        ("carol", False, False),
        ("victor", False, False),
    ],
)
def test_the_state_shows_only_the_points_owner_their_attempts(
    client, scenario, actor, can, sees_attempt
):
    f = scenario
    login(client, getattr(f, actor))
    body = match(client, f.core_leg.pk, "GET").json()
    assert body["can_request"] is can
    assert (body["latest"] is not None) is sees_attempt
    if sees_attempt:
        assert body["latest"]["reason"] == "no_match"


def test_a_leg_on_an_invisible_trip_is_not_found(client, scenario):
    f = scenario
    with as_owner():
        leg = LegFactory(trip=f.trips["private"], author=f.alice)
    login(client, f.carol)
    assert match(client, leg.pk).status_code == 404
    assert match(client, leg.pk, "GET").status_code == 404


def test_only_drive_and_bus_legs_with_times(client, scenario):
    f = scenario
    with as_owner():
        walk = LegFactory(trip=f.trips["family"], author=f.alice, mode="walk")
        untimed = LegFactory(trip=f.trips["family"], author=f.alice, start_utc=None, end_utc=None)
    login(client, f.alice)
    assert match(client, walk.pk).status_code == 422
    assert match(client, untimed.pk).status_code == 422
    assert match(client, walk.pk, "GET").json()["can_request"] is False


def test_one_queued_match_and_none_once_matched(client, scenario):
    f = scenario
    login(client, f.alice)
    assert match(client, f.core_leg.pk).status_code == 202
    assert match(client, f.core_leg.pk).status_code == 409
    with as_owner():
        MapMatch.objects.filter(leg=f.core_leg).delete()
        matched = Route.objects.create(
            leg=f.core_leg,
            version=2,
            geom=f.route.geom,
            kind=Route.Kind.MAP_MATCHED,
            produced_at=timezone.now(),
            created_by=f.alice,
            length_m=1.0,
        )
        Leg.objects.filter(pk=f.core_leg.pk).update(current_route=matched)
    assert match(client, f.core_leg.pk).status_code == 409


@pytest.mark.parametrize("actor", ["admin", "alice", "bob", "carol", "victor"])
@pytest.mark.parametrize("line_by", ["alice", "admin"])
def test_the_state_says_when_the_gps_line_came_from_someone_else(client, scenario, actor, line_by):
    """D-1, D-410: a GPS line made from another account's history (a transferred trip) isn't
    matched automatically; the points owner is told why, nobody else is told anything."""
    f = scenario
    with as_owner():
        gps = Route.objects.create(
            leg=f.core_leg,
            version=2,
            geom=f.route.geom,
            kind=Route.Kind.GPS,
            produced_at=timezone.now(),
            created_by=getattr(f, line_by),
            length_m=1.0,
        )
        Leg.objects.filter(pk=f.core_leg.pk).update(current_route=gps)
    login(client, getattr(f, actor))
    body = match(client, f.core_leg.pk, "GET").json()
    assert body["gps_line_from_other"] is (actor == "alice" and line_by == "admin")
