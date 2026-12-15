"""Routing the imported trips' road legs once (work-order item 48, D-520): `route_legs`.

Synthetic users, trips and public city centres; the routing providers are the recording fake
(tests/routing_fakes.py), so nothing leaves the test."""

import datetime as dt
import io

import pytest
import requests
from django.contrib.gis.geos import Point
from django.core.management import call_command

from tests.factories import (
    LegFactory,
    ParticipantFactory,
    RouteFactory,
    TripFactory,
    UserFactory,
    user_with_person,
)
from tests.helpers import as_owner
from tests.routing_fakes import STATUS, FakeResponse, ors_answer, osrm_answer
from travel.trips import route_backfill
from travel.trips.models import Leg, Place, Route, Stop, Trip

pytestmark = pytest.mark.django_db(databases=["default", "ratelimit"])

WICHITA = (-97.3301, 37.6872)
SALINA = (-97.6114, 38.8403)
MONTREAL = (-73.5673, 45.5017)
QUEBEC_CITY = (-71.2080, 46.8139)
PARIS = (2.3522, 48.8566)
LYON = (4.8357, 45.7640)

VALHALLA_OK = {"8002/route": FakeResponse(200, osrm_answer()), "/status": STATUS}


@pytest.fixture
def routing(fake, settings):
    settings.VALHALLA_COVERAGE = "north-america"
    return fake


def _place(owner, lonlat):
    return Place.objects.create(owner=owner, name="", point=Point(*lonlat, srid=4326))


def _leg(trip, a, b, *, mode="drive", author=None, **extra):
    author = author or trip.owner
    stops = [
        Stop.objects.create(trip=trip, place=_place(author, p), kind="visit", author=author)
        if p
        else None
        for p in (a, b)
    ]
    return LegFactory(
        trip=trip,
        mode=mode,
        author=author,
        origin_stop=stops[0],
        destination_stop=stops[1],
        **extra,
    )


@pytest.fixture
def world(db):
    """Alice's trips: legs to route, and every kind of leg the run must leave alone."""
    w = type("World", (), {})()
    with as_owner():
        w.alice = UserFactory()
        w.bob = UserFactory()
        trip = TripFactory(
            owner=w.alice, start_date=dt.date(2019, 7, 1), end_date=dt.date(2019, 7, 9)
        )
        w.drive = _leg(trip, WICHITA, SALINA)
        w.bus = _leg(trip, MONTREAL, QUEBEC_CITY, mode="bus")
        w.flight = _leg(trip, WICHITA, MONTREAL, mode="flight")
        w.other = _leg(trip, WICHITA, SALINA, mode="other")
        w.walk = _leg(trip, WICHITA, SALINA, mode="walk")
        w.routed = _leg(trip, WICHITA, SALINA)
        w.routed_route = RouteFactory(leg=w.routed)
        Leg.objects.filter(pk=w.routed.pk).update(current_route=w.routed_route)
        # An older version with no current route is still a saved route (rule 5).
        w.old_version = _leg(trip, WICHITA, SALINA)
        RouteFactory(leg=w.old_version)
        w.no_end = _leg(trip, WICHITA, None)
        w.same_place = _leg(trip, WICHITA, WICHITA)
        w.abroad = _leg(trip, PARIS, LYON)
        later = TripFactory(
            owner=w.alice, start_date=dt.date(2023, 3, 1), end_date=dt.date(2023, 3, 2)
        )
        w.later = _leg(later, SALINA, WICHITA)
        candidate = TripFactory(owner=w.alice, status=Trip.Status.CANDIDATE)
        w.candidate = _leg(candidate, WICHITA, SALINA)
        w.bobs = _leg(TripFactory(owner=w.bob), WICHITA, SALINA)
        w.trip, w.later_trip = trip, later
    return w


def _run(user_ids, apply=True, **kwargs):
    lines: list[str] = []
    sleeps: list[float] = []
    filters = kwargs.pop("filters", route_backfill.Filters())
    report = route_backfill.run(
        user_ids, filters, apply=apply, log=lines.append, sleep=sleeps.append, **kwargs
    )
    return report, lines, sleeps


def _routes(leg):
    with as_owner():
        return list(Route.objects.filter(leg=leg).order_by("version"))


def test_dry_run_lists_only_unrouted_road_legs_and_saves_nothing(routing, world):
    rec = routing({})
    report, lines, _ = _run([world.alice.pk], apply=False)
    listed = {int(line.split()[1]) for line in lines if line.startswith("  leg ")}
    assert listed == {world.drive.pk, world.bus.pk, world.later.pk}
    assert report.counts["would route"] == 3
    assert report.counts["skipped: no start or end place"] == 1
    assert report.counts["skipped: starts and ends at the same place"] == 1
    assert report.counts["skipped: outside the self-hosted coverage"] == 1
    assert rec.calls == []
    with as_owner():
        assert Route.objects.count() == 2


def test_apply_routes_each_leg_once_through_the_routing_service(routing, world):
    rec = routing(VALHALLA_OK)
    report, _, sleeps = _run([world.alice.pk], delay=1.5)
    assert report.counts["routed"] == 3 and not report.failures
    assert sleeps == [1.5, 1.5]  # between requests, not before the first
    for leg in (world.drive, world.bus, world.later):
        (route,) = _routes(leg)
        assert (route.version, route.kind, route.engine) == (1, "routed", "valhalla")
        assert route.created_by_id == world.alice.pk
        assert route.sources[0]["verified"] is True
        assert route.note == route_backfill.NOTE
        with as_owner():
            leg.refresh_from_db()
        assert leg.current_route_id == route.pk and leg.distance_m == route.length_m
    assert all("8002/" in url for url in rec.urls())  # nothing went to a hosted provider


def test_legs_with_a_saved_route_and_other_modes_are_never_touched(routing, world):
    routing(VALHALLA_OK)
    _run([world.alice.pk])
    assert [r.pk for r in _routes(world.routed)] == [world.routed_route.pk]
    assert len(_routes(world.old_version)) == 1
    for leg in (world.flight, world.other, world.walk, world.candidate, world.abroad):
        assert _routes(leg) == []
    assert _routes(world.bobs) == []  # not asked for Bob


def test_running_again_carries_on_and_routes_nothing_twice(routing, world):
    routing(VALHALLA_OK)
    first, _, _ = _run([world.alice.pk], limit=2)
    assert first.counts["routed"] == 2
    second, _, _ = _run([world.alice.pk])
    assert second.counts["routed"] == 1
    third, _, _ = _run([world.alice.pk])
    assert third.counts["routed"] == 0
    for leg in (world.drive, world.bus, world.later):
        assert len(_routes(leg)) == 1


def test_trip_and_date_filters(routing, world):
    routing(VALHALLA_OK)
    by_trip, _, _ = _run(
        [world.alice.pk], apply=False, filters=route_backfill.Filters(trips=[world.later_trip.pk])
    )
    assert by_trip.counts["would route"] == 1
    since, _, _ = _run(
        [world.alice.pk], apply=False, filters=route_backfill.Filters(since=dt.date(2020, 1, 1))
    )
    assert since.counts["would route"] == 1
    until, _, _ = _run(
        [world.alice.pk], apply=False, filters=route_backfill.Filters(until=dt.date(2020, 1, 1))
    )
    assert until.counts["would route"] == 2


def test_valhalla_down_stops_the_run_and_saves_nothing(routing, world, settings):
    settings.VALHALLA_RETRY_SECONDS = 0  # ask every time, as a long run after the pause would
    rec = routing({"8002/route": requests.ConnectionError("synthetic: desktop off")})
    report, _, _ = _run([world.alice.pk])
    assert report.counts["failed"] == 3 and report.stopped
    assert {reason for _, reason in report.failures} == {route_backfill.UNAVAILABLE}
    assert not any("ors" in u or "fossgis" in u for u in rec.urls())  # no hosted fallback
    with as_owner():
        assert Route.objects.count() == 2


def test_a_leg_with_no_road_route_is_reported_and_the_run_goes_on(routing, world):
    routing(
        {
            "8002/route": [
                FakeResponse(400, {"code": "NoRoute"}),
                FakeResponse(200, osrm_answer()),
                FakeResponse(200, osrm_answer()),
            ],
            "/status": STATUS,
        }
    )
    report, _, _ = _run([world.alice.pk])
    assert report.counts["routed"] == 2
    assert report.failures == [(world.drive.pk, "no road route connects these points")]
    assert _routes(world.drive) == []


def test_hosted_allows_the_fallback_outside_coverage(routing, world, settings):
    settings.ORS_API_KEY = "synthetic-key"
    rec = routing({**VALHALLA_OK, "ors.invalid": FakeResponse(200, ors_answer())})
    report, _, _ = _run([world.alice.pk], hosted=True)
    assert report.counts["routed"] == 4
    assert _routes(world.abroad)[0].engine == "ors"
    assert any("ors.invalid" in u for u in rec.urls())


def test_a_contributed_leg_is_routed_as_its_author_only(routing, db):
    routing(VALHALLA_OK)
    with as_owner():
        owner, contributor = UserFactory(), user_with_person()
        trip = TripFactory(owner=owner)
        ParticipantFactory(trip=trip, person=contributor.person)
        leg = _leg(trip, WICHITA, SALINA, author=contributor, is_contribution=True)
    report, _, _ = _run([owner.pk])
    assert report.counts["routed"] == 0  # the owner's run leaves the contributor's leg alone
    report, _, _ = _run([contributor.pk])
    assert report.counts["routed"] == 1
    (route,) = _routes(leg)
    assert route.created_by_id == contributor.pk


def test_a_viewer_owner_cannot_have_routes_saved(routing, db):
    routing(VALHALLA_OK)
    with as_owner():
        viewer = UserFactory(role="viewer")
        leg = _leg(TripFactory(owner=viewer), WICHITA, SALINA)
    report, _, _ = _run([viewer.pk])
    assert report.counts["skipped: not allowed to edit"] == 1
    assert _routes(leg) == []


def test_the_command_is_a_dry_run_unless_told(routing, world):
    routing(VALHALLA_OK)
    out = io.StringIO()
    call_command("route_legs", "--user", str(world.alice.pk), stdout=out)
    assert "would route: 3" in out.getvalue() and "dry run" in out.getvalue()
    assert _routes(world.drive) == []
    out = io.StringIO()
    call_command("route_legs", "--user", str(world.alice.pk), "--apply", "--delay", "0", stdout=out)
    assert "routed: 3" in out.getvalue()
    assert len(_routes(world.drive)) == 1
