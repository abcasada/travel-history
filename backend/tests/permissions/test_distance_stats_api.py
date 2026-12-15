"""Distance and flight statistics (item 29, D-210; PLAN.md §6.3 rows "Distance and flight
statistics"): a person's distances and flights show each caller exactly the trips the caller may
see, at the API level for every actor and at the SQL level as `travel_app` (the legs, routes and
flight records the sums read are under row-level security; nothing is cached).

Bob is on all four of Alice's trips; each trip has one flight Bob was on, between a different
pair of SYNTHETIC-subset airports, so the airports a caller gets name the trips they can see."""

import pytest
from django.db import connection

from tests.factories import LegFactory
from tests.flight_data import load_reference
from tests.helpers import as_owner
from travel.core import policy
from travel.core.rls import set_context
from travel.geo.models import Airport
from travel.stats.distances import person_legs

pytestmark = pytest.mark.django_db

ACTORS = ("admin", "alice", "bob", "carol", "victor", "ivan", "anon")
TRIP_FLIGHT = {
    "private": ("MCI", "DEN"),
    "participants": ("ORD", "JFK"),
    "family": ("LAX", "HKG"),
    "public": ("LHR", "OSL"),
}
SEES = {
    "admin": {"family", "public"},
    "alice": {"private", "participants", "family", "public"},
    "bob": {"participants", "family", "public"},
    "carol": {"family", "public"},
    "victor": {"family", "public"},
    "ivan": set(),
    "anon": set(),
}
URL = "/api/v1/stats"


@pytest.fixture
def flights(family):
    load_reference()
    with as_owner():
        airports = {a.iata_code: a for a in Airport.objects.exclude(iata_code="")}
        family.flight_legs = {}
        for vis, (a, b) in TRIP_FLIGHT.items():
            family.flight_legs[vis] = LegFactory(
                trip=family.trips[vis],
                author=family.alice,
                mode="flight",
                sequence=10,
                origin_airport=airports[a],
                destination_airport=airports[b],
            )
    return family


def airports_of(visibilities: set[str]) -> set[str]:
    return {code for vis in visibilities for code in TRIP_FLIGHT[vis]}


def login(client, user):
    if user is not None:
        with as_owner():
            client.force_login(user)


@pytest.mark.parametrize("actor", ACTORS)
def test_api_flights_come_from_the_trips_the_caller_sees(client, flights, actor):
    user = getattr(flights, actor)
    login(client, user)
    response = client.get(f"{URL}/flights", {"person_id": flights.bob.person_id})
    if actor == "anon":
        assert response.status_code == 401
        return
    if actor == "ivan":
        assert response.status_code in (401, 403)
        return
    assert response.status_code == 200
    body = response.json()
    assert {a["code"] for a in body["airports"]} == airports_of(SEES[actor])
    assert body["flights"] == len(SEES[actor])
    assert body["person"] == {"id": flights.bob.person_id, "display_name": "Bob", "nickname": ""}
    for ref in (body["longest"], body["shortest"]):
        trip = next(t for t in flights.trips.values() if t.pk == ref["trip_id"])
        assert policy.can_view_trip(user, trip)


@pytest.mark.parametrize("actor", ACTORS)
def test_api_distances_come_from_the_trips_the_caller_sees(client, flights, actor):
    user = getattr(flights, actor)
    login(client, user)
    response = client.get(f"{URL}/distances", {"person_id": flights.bob.person_id})
    if actor in ("anon", "ivan"):
        assert response.status_code in (401, 403)
        return
    assert response.status_code == 200
    body = response.json()
    modes = {row["mode"]: row["legs"] for row in body["by_mode"]}
    assert modes.get("flight", 0) == len(SEES[actor])
    # The family trip's two drives (Alice's and Bob's own contribution; no current route) are
    # left out and counted, for those who see it.
    excluded = 2 if "family" in SEES[actor] else 0
    assert body["excluded"]["legs"] == excluded


@pytest.mark.parametrize("actor", ["admin", "bob", "carol", "victor"])
def test_api_a_person_the_caller_cant_see_is_404(client, flights, actor):
    login(client, getattr(flights, actor))
    person = flights.alices_private_person.pk
    assert client.get(f"{URL}/distances", {"person_id": person}).status_code == 404
    assert client.get(f"{URL}/flights", {"person_id": person}).status_code == 404


def test_api_defaults_to_the_callers_person_and_validates_the_year(client, flights):
    login(client, flights.bob)
    body = client.get(f"{URL}/flights").json()
    assert body["person"]["id"] == flights.bob.person_id
    assert client.get(f"{URL}/flights", {"year": 1800}).status_code == 422
    assert client.get(f"{URL}/distances", {"year": 1999}).json()["legs"] == 0
    with as_owner():
        flights.bob.person = None
        flights.bob.save(update_fields=["person"])
    assert client.get(f"{URL}/distances").status_code == 422


# --- SQL level (travel_app under each actor's context) -----------------------------------------


@pytest.mark.parametrize("actor", ACTORS)
def test_rls_the_legs_read_follow_trip_visibility(flights, actor):
    """The service reads as the caller: as `travel_app`, the legs it returns are exactly those of
    trips the caller may view, whatever `policy.visible_trips` said (RLS is the second lock)."""
    user = getattr(flights, actor)
    set_context(user.pk if user else None)
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_user")
        assert cursor.fetchone()[0] == "travel_app"
    got = {leg.id for leg in person_legs(user, flights.bob.person) if leg.mode == "flight"}
    assert got == {flights.flight_legs[v].pk for v in SEES[actor]}
    # Even with the policy filter bypassed, the leg table hides the others' trips.
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id FROM trips_leg WHERE id = ANY(%s)",
            [[lg.pk for lg in flights.flight_legs.values()]],
        )
        visible = {row[0] for row in cursor.fetchall()}
    assert visible == {flights.flight_legs[v].pk for v in SEES[actor]}
