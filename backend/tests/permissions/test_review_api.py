"""The review queue (item 18, D-200) for every actor of the synthetic family, at the API and at
the SQL level as travel_app: candidates of every kind are their owner's alone until confirmed,
whatever their visibility (not even the Admin's); their detection evidence stays the owner's
after confirmation; review flags are resolved by the trip's owner; Viewers review nothing."""

import datetime as dt

import pytest
from django.contrib.gis.geos import Point
from django.db import connection, transaction
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange

from tests.helpers import as_owner
from travel.core.rls import rls_context
from travel.trips.models import (
    Leg,
    Place,
    ReviewFlag,
    Stop,
    Trip,
    TripDetection,
    TripParticipant,
)

pytestmark = pytest.mark.django_db

ACTORS = ("admin", "alice", "bob", "carol", "victor", "ivan", "anon")
OTHERS = ("admin", "bob", "carol", "victor")
API = "/api/v1"


def client_for(client, f, actor):
    if actor != "anon":
        with as_owner():
            client.force_login(getattr(f, actor))
    return client


def _candidate(f, day: int, legs: int = 2) -> Trip:
    """A detected candidate of alice's, shared with the family on purpose: being a candidate
    must hide it anyway."""
    start = dt.datetime(2025, 3, day, 14, tzinfo=dt.UTC)
    trip = Trip.objects.create(
        owner=f.alice,
        title=f"Detected {day}",
        status="candidate",
        source="detected",
        visibility="family",
        start_date=start.date(),
        end_date=start.date() + dt.timedelta(days=1),
    )
    TripParticipant.objects.create(trip=trip, person=f.bob.person, added_by=f.alice)
    place = Place.objects.create(owner=f.alice, name="Synthetic hotel", point=Point(-94.5, 39.1))
    Stop.objects.create(
        trip=trip,
        place=place,
        kind="lodging",
        author=f.alice,
        arrive_utc=start + dt.timedelta(hours=3),
        depart_utc=start + dt.timedelta(hours=20),
    )
    for k in range(legs):
        Leg.objects.create(
            trip=trip,
            sequence=k + 1,
            mode="drive",
            author=f.alice,
            start_utc=start + dt.timedelta(hours=20 * k),
            end_utc=start + dt.timedelta(hours=20 * k + 3),
        )
    TripDetection.objects.create(
        trip=trip,
        owner=f.alice,
        kind="overnight",
        fingerprint=f"{day:064x}",
        time_range=DateTimeTZRange(start, start + dt.timedelta(hours=23), "[]"),
        content_hash="c",
        source_hash="s",
        algorithm="trips-v1",
        evidence={"nights_away": 1, "max_distance_km": 240.0},
    )
    trip.detection_fingerprint = f"{day:064x}"
    trip.save()
    return trip


@pytest.fixture
def review(scenario):
    with as_owner():
        first = _candidate(scenario, 3)
        second = _candidate(scenario, 10)
        fam = scenario.trips["family"]
        flag = ReviewFlag.objects.create(trip=fam, reason="source_changed", details={"x": 1})
        Trip.objects.filter(pk=fam.pk).update(needs_review=True)
    return first, second, flag


@pytest.mark.parametrize("actor", ACTORS)
def test_list_candidates(client, scenario, review, actor):
    first, second, _ = review
    response = client_for(client, scenario, actor).get(f"{API}/review/candidates")
    if actor in ("ivan", "anon"):
        assert response.status_code == 401
        return
    if actor == "victor":
        assert response.status_code == 403
        return
    assert response.status_code == 200
    rows = response.json()
    if actor != "alice":
        assert rows == []
        return
    assert [r["id"] for r in rows] == [first.pk, second.pk]
    assert rows[0]["detection"]["evidence"]["nights_away"] == 1
    assert rows[0]["next_id"] == second.pk and rows[1]["previous_id"] == first.pk
    assert [s["kind"] for s in rows[0]["stops"]] == ["lodging"]
    assert len(rows[0]["legs"]) == 2


@pytest.mark.parametrize("actor", ACTORS)
def test_confirm(client, scenario, review, actor):
    first, _, _ = review
    response = client_for(client, scenario, actor).post(
        f"{API}/review/candidates/{first.pk}/confirm"
    )
    with as_owner():
        first.refresh_from_db()
    if actor in ("ivan", "anon"):
        assert response.status_code == 401
    elif actor == "alice":
        assert response.status_code == 200
        assert response.json()["status"] == "confirmed"
        assert first.status == "confirmed" and first.locked and first.visibility == "family"
        # Confirmed: now shared as its visibility says, but the evidence stays alice's.
        with rls_context(scenario.bob.pk):
            assert Trip.objects.filter(pk=first.pk).exists()
            assert not TripDetection.objects.filter(trip=first).exists()
        return
    else:
        assert response.status_code == 404
    assert first.status == "candidate" and not first.locked


@pytest.mark.parametrize("actor", ACTORS)
def test_reject(client, scenario, review, actor):
    first, _, _ = review
    response = client_for(client, scenario, actor).post(
        f"{API}/review/candidates/{first.pk}/reject"
    )
    with as_owner():
        exists = Trip.objects.filter(pk=first.pk).exists()
    if actor in ("ivan", "anon"):
        assert response.status_code == 401
    elif actor == "alice":
        assert response.status_code == 204 and not exists
        return
    else:
        assert response.status_code == 404
    assert exists


@pytest.mark.parametrize("actor", ACTORS)
def test_split(client, scenario, review, actor):
    first, _, _ = review
    with as_owner():
        leg = first.legs.order_by("sequence").first()
    response = client_for(client, scenario, actor).post(
        f"{API}/review/candidates/{first.pk}/split",
        {"after_leg_id": leg.pk, "title": "Second half"},
        content_type="application/json",
    )
    with as_owner():
        legs = first.legs.count()
    if actor in ("ivan", "anon"):
        assert response.status_code == 401
    elif actor == "alice":
        assert response.status_code == 200
        parts = response.json()
        assert [len(p["legs"]) for p in parts] == [1, 1] and parts[1]["title"] == "Second half"
        return
    else:
        assert response.status_code == 404
    assert legs == 2


@pytest.mark.parametrize("actor", ACTORS)
def test_merge(client, scenario, review, actor):
    first, second, _ = review
    response = client_for(client, scenario, actor).post(
        f"{API}/review/merge", {"ids": [second.pk, first.pk]}, content_type="application/json"
    )
    with as_owner():
        both = Trip.objects.filter(pk__in=[first.pk, second.pk]).count()
    if actor in ("ivan", "anon"):
        assert response.status_code == 401
    elif actor == "alice":
        assert response.status_code == 200
        body = response.json()
        assert body["id"] == first.pk and len(body["legs"]) == 4 and both == 1
        return
    else:
        assert response.status_code == 404
    assert both == 2


def test_merge_needs_two_candidates(client, scenario, review):
    first, _, _ = review
    client = client_for(client, scenario, "alice")
    same = client.post(
        f"{API}/review/merge", {"ids": [first.pk, first.pk]}, content_type="application/json"
    )
    assert same.status_code == 422
    confirmed = client.post(
        f"{API}/review/merge",
        {"ids": [first.pk, scenario.trips["private"].pk]},
        content_type="application/json",
    )
    assert confirmed.status_code == 404


@pytest.mark.parametrize("actor", ACTORS)
def test_detect(client, scenario, review, actor):
    response = client_for(client, scenario, actor).post(f"{API}/review/detect")
    if actor in ("ivan", "anon"):
        assert response.status_code == 401
    elif actor == "victor":
        assert response.status_code == 403
    else:
        assert response.status_code == 202 and response.json() == {"queued": True}


@pytest.mark.parametrize("actor", ACTORS)
def test_flags(client, scenario, review, actor):
    _, _, flag = review
    c = client_for(client, scenario, actor)
    listed = c.get(f"{API}/review/flags")
    resolved = c.post(f"{API}/review/flags/{flag.pk}/resolve")
    with as_owner():
        flag.refresh_from_db()
        needs_review = Trip.objects.get(pk=flag.trip_id).needs_review
    if actor in ("ivan", "anon"):
        assert listed.status_code == resolved.status_code == 401
    elif actor == "alice":
        assert [f["id"] for f in listed.json()] == [flag.pk]
        assert resolved.status_code == 200 and resolved.json()["resolved_at"]
        assert flag.resolved_at is not None and not needs_review
        return
    elif actor == "victor":
        assert listed.status_code == 403 and resolved.status_code == 404
    else:
        # The Admin may edit alice's family trip, but its flags are hers to resolve.
        assert listed.status_code == 200 and listed.json() == []
        assert resolved.status_code == 404
    assert flag.resolved_at is None and needs_review


def test_the_flights_page_still_reviews_flight_candidates_only(client, scenario, review):
    response = client_for(client, scenario, "alice").get(f"{API}/flights/candidates")
    assert response.status_code == 200 and response.json() == []


# --- SQL level, as travel_app ----------------------------------------------------------------


@pytest.mark.parametrize("actor", OTHERS)
def test_a_shared_candidate_is_invisible_to_everyone_else(scenario, review, actor):
    first, _, _ = review
    user = getattr(scenario, actor)
    with rls_context(user.pk):
        assert not Trip.objects.filter(pk=first.pk).exists()
        assert not Leg.objects.filter(trip_id=first.pk).exists()
        assert not Stop.objects.filter(trip_id=first.pk).exists()
        assert not TripParticipant.objects.filter(trip_id=first.pk).exists()
        assert not TripDetection.objects.exists()
        assert Trip.objects.filter(pk=first.pk).update(status="confirmed") == 0
        assert Trip.objects.filter(pk=first.pk).delete()[0] == 0
        assert Leg.objects.filter(trip_id=first.pk).update(mode="walk") == 0


def test_evidence_can_only_be_written_for_ones_own_trip(scenario, review):
    first, _, _ = review
    with (
        rls_context(scenario.bob.pk),
        pytest.raises(Exception, match="row-level security"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute(
            "INSERT INTO trips_tripdetection (trip_id, owner_id, kind, fingerprint, time_range,"
            " content_hash, source_hash, flagged_source_hash, algorithm, evidence, created_at,"
            " updated_at) VALUES (%s, %s, 'day', 'f', tstzrange(now(), now()), '', '', '', 'x',"
            " '{}', now(), now())",
            [first.pk, scenario.bob.pk],
        )


def test_the_admin_cannot_confirm_a_shared_candidate_in_sql(scenario, review):
    first, _, _ = review
    with rls_context(scenario.admin.pk), connection.cursor() as cursor:
        cursor.execute("UPDATE trips_trip SET status = 'confirmed' WHERE id = %s", [first.pk])
        assert cursor.rowcount == 0
