"""Flight grouping and the candidate review (item 11, milestone 3.3) for every actor of the
synthetic family, at the API and at the SQL level as travel_app: flight records, their links and
the candidates made from them are their owner's alone (not even the Admin's); Viewers group
nothing (D-27)."""

import datetime as dt

import pytest
from django.db import connection, transaction

from tests.flight_data import load_reference
from tests.helpers import as_owner
from travel.core.rls import rls_context
from travel.flights import grouping
from travel.flights.models import FlightLink, FlightRecord
from travel.geo.models import Airport
from travel.trips.models import Trip

pytestmark = pytest.mark.django_db

ACTORS = ("admin", "alice", "bob", "carol", "victor", "ivan", "anon")
OTHERS = ("admin", "bob", "carol", "victor")
API = "/api/v1"


def client_for(client, f, actor):
    if actor != "anon":
        with as_owner():
            client.force_login(getattr(f, actor))
    return client


@pytest.fixture
def candidate(scenario):
    """Alice's round trip MCI-DEN-MCI, grouped into one private candidate."""
    load_reference()
    with as_owner():
        airports = {a.iata_code: a for a in Airport.objects.filter(iata_code__in=["MCI", "DEN"])}
        for n, (origin, destination, day) in enumerate([("MCI", "DEN", 1), ("DEN", "MCI", 5)]):
            FlightRecord.objects.create(
                owner=scenario.alice,
                row_key=f"grouping-{n}",
                content_hash="c" * 64,
                row_number=10 + n,
                status=FlightRecord.Status.RESOLVED,
                date=dt.date(2019, 3, day),
                date_precision="day",
                from_code=origin,
                to_code=destination,
                origin_airport=airports[origin],
                destination_airport=airports[destination],
            )
    with rls_context(scenario.alice.pk):
        grouping.group_flights(scenario.alice)
        return Trip.objects.get(owner=scenario.alice, status=Trip.Status.CANDIDATE)


@pytest.mark.parametrize("actor", ACTORS)
def test_overview(client, scenario, candidate, actor):
    response = client_for(client, scenario, actor).get(f"{API}/flights/overview")
    if actor in ("ivan", "anon"):
        assert response.status_code == 401
        return
    assert response.status_code == 200
    body = response.json()
    if actor == "alice":
        assert body == {
            "records": 3,
            "unmatched": 1,
            "pending": 0,
            "linked": 2,
            "dismissed": 0,
            "candidates": 1,
        }
    else:
        assert body["records"] == 0 and body["candidates"] == 0 and body["linked"] == 0


@pytest.mark.parametrize("actor", ACTORS)
def test_candidates_list(client, scenario, candidate, actor):
    response = client_for(client, scenario, actor).get(f"{API}/flights/candidates")
    if actor in ("ivan", "anon"):
        assert response.status_code == 401
        return
    if actor == "victor":
        assert response.status_code == 403
        return
    assert response.status_code == 200
    rows = response.json()
    if actor == "alice":
        assert [r["id"] for r in rows] == [candidate.pk]
        legs = rows[0]["legs"]
        assert [(g["origin_iata"], g["destination_iata"]) for g in legs] == [
            ("MCI", "DEN"),
            ("DEN", "MCI"),
        ]
        assert all(g["routed"] and g["record_id"] for g in legs)
    else:
        assert rows == []


@pytest.mark.parametrize("actor", ACTORS)
def test_group(client, scenario, candidate, actor):
    response = client_for(client, scenario, actor).post(f"{API}/flights/group")
    if actor in ("ivan", "anon"):
        assert response.status_code == 401
        return
    if actor == "victor":
        assert response.status_code == 403
        return
    assert response.status_code == 200
    assert response.json()["legs_created"] == 0  # alice's are linked; nobody else has records
    with as_owner():
        assert Trip.objects.filter(source="flight_import").count() == 1


@pytest.mark.parametrize("actor", ACTORS)
def test_confirm(client, scenario, candidate, actor):
    response = client_for(client, scenario, actor).post(
        f"{API}/flights/candidates/{candidate.pk}/confirm"
    )
    with as_owner():
        candidate.refresh_from_db()
    if actor in ("ivan", "anon"):
        assert response.status_code == 401
    elif actor == "alice":
        assert response.status_code == 200
        assert response.json()["status"] == "confirmed"
        assert candidate.status == "confirmed" and candidate.visibility == "participants"
        return
    else:
        assert response.status_code == 404
    assert candidate.status == "candidate"


@pytest.mark.parametrize("actor", ACTORS)
def test_split(client, scenario, candidate, actor):
    with as_owner():
        first_leg = candidate.legs.order_by("sequence").first()
    response = client_for(client, scenario, actor).post(
        f"{API}/flights/candidates/{candidate.pk}/split",
        {"after_leg_id": first_leg.pk},
        content_type="application/json",
    )
    with as_owner():
        count = Trip.objects.filter(source="flight_import").count()
    if actor in ("ivan", "anon"):
        assert response.status_code == 401
    elif actor == "alice":
        assert response.status_code == 200
        first, second = response.json()
        assert len(first["legs"]) == 1 and len(second["legs"]) == 1
        assert second["title"] == "DEN → MCI" and second["legs"][0]["record_id"]
        assert count == 2
        return
    else:
        assert response.status_code == 404
    assert count == 1


def test_split_after_the_last_leg_is_refused(client, scenario, candidate):
    with as_owner():
        last = candidate.legs.order_by("sequence").last()
    response = client_for(client, scenario, "alice").post(
        f"{API}/flights/candidates/{candidate.pk}/split",
        {"after_leg_id": last.pk},
        content_type="application/json",
    )
    assert response.status_code == 422


@pytest.mark.parametrize("actor", ACTORS)
def test_reject(client, scenario, candidate, actor):
    response = client_for(client, scenario, actor).post(
        f"{API}/flights/candidates/{candidate.pk}/reject"
    )
    with as_owner():
        exists = Trip.objects.filter(pk=candidate.pk).exists()
        links = list(FlightLink.objects.values_list("leg_id", flat=True))
    if actor in ("ivan", "anon"):
        assert response.status_code == 401
    elif actor == "alice":
        assert response.status_code == 204
        assert not exists and links == [None, None]
        return
    else:
        assert response.status_code == 404
    assert exists


def test_confirmed_trip_is_not_a_candidate(client, scenario, candidate):
    client = client_for(client, scenario, "alice")
    trip = scenario.trips["family"]
    assert client.post(f"{API}/flights/candidates/{trip.pk}/confirm").status_code == 404
    assert client.post(f"{API}/flights/candidates/{trip.pk}/reject").status_code == 404


# --- SQL level, as travel_app ----------------------------------------------------------------


@pytest.mark.parametrize("actor", OTHERS)
def test_links_and_candidates_are_invisible_to_others(scenario, candidate, actor):
    user = getattr(scenario, actor)
    with rls_context(user.pk):
        assert FlightLink.objects.count() == 0
        assert not Trip.objects.filter(pk=candidate.pk).exists()
        # Nor can they confirm or delete it behind the API.
        assert Trip.objects.filter(pk=candidate.pk).update(status="confirmed") == 0
        assert Trip.objects.filter(pk=candidate.pk).delete()[0] == 0
        assert FlightLink.objects.all().update(leg=None) == 0


def test_a_link_cannot_point_at_someone_elses_leg(scenario, candidate):
    with rls_context(scenario.alice.pk):
        link = FlightLink.objects.first()
        with (
            pytest.raises(Exception, match="row-level security"),
            transaction.atomic(),
            connection.cursor() as c,
        ):
            c.execute(
                "UPDATE flights_flightlink SET leg_id = %s WHERE id = %s",
                [scenario.bob_leg.pk, link.pk],
            )


def test_a_link_cannot_be_made_for_someone_else(scenario, candidate):
    with rls_context(scenario.bob.pk):
        record = None
        with as_owner():
            record = FlightRecord.objects.filter(owner=scenario.alice).first()
        with (
            pytest.raises(Exception, match="row-level security"),
            transaction.atomic(),
            connection.cursor() as c,
        ):
            c.execute(
                "INSERT INTO flights_flightlink (owner_id, record_id, how, created_at) "
                "VALUES (%s, %s, 'matched', now())",
                [scenario.alice.pk, record.pk],
            )
