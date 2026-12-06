"""Territory statistics (item 28, D-180; PLAN.md §6.3 rows "Territory statistics"): a person's
territories show each caller exactly the trips the caller may see, at the API level for every
actor and at the SQL level as `travel_app` (row-level security on `stats_territoryvisit` and
`stats_tripterritorystate` against `policy.can_view_trip`); only a trip's owner writes its rows.

Bob is on all four of Alice's trips; each trip has a stop in its own SYNTHETIC country (private
XP, participants XQ, family XF, public XU), and the family trip also its Wichita stop and route
(US)."""

import pytest
from django.contrib.auth.models import AnonymousUser
from django.contrib.gis.geos import Point
from django.db import DatabaseError, transaction
from django.utils import timezone

from tests.helpers import as_owner
from tests.territory_data import make_world, small_country_point
from travel.core import policy
from travel.core.rls import rls_context, set_context
from travel.stats import api as stats_api
from travel.stats.models import TerritoryVisit, TripTerritoryState
from travel.stats.territories import refresh_owner
from travel.trips.models import Place, Stop

pytestmark = pytest.mark.django_db

ACTORS = ("admin", "alice", "bob", "carol", "victor", "ivan", "anon")
TRIP_COUNTRY = {"private": "XP", "participants": "XQ", "family": "XF", "public": "XU"}
SEES = {
    "admin": {"family", "public"},
    "alice": {"private", "participants", "family", "public"},
    "bob": {"participants", "family", "public"},
    "carol": {"family", "public"},
    "victor": {"family", "public"},
    "ivan": set(),
    "anon": set(),
}
URL = "/api/v1/stats/territories"


def countries_of(visibilities: set[str]) -> set[str]:
    found = {TRIP_COUNTRY[v] for v in visibilities}
    return found | ({"US"} if "family" in visibilities else set())


@pytest.fixture
def stats(family, monkeypatch):
    make_world()
    with as_owner():
        for vis, trip in family.trips.items():
            place = Place.objects.create(
                owner=family.alice, name=f"Synthetic {vis}", point=small_country_point(
                    TRIP_COUNTRY[vis]
                )
            )
            Stop.objects.create(trip=trip, place=place, kind="lodging", author=family.alice)
    with rls_context(family.alice.pk):
        refresh_owner(family.alice.pk)
    family.refreshes = []
    monkeypatch.setattr(stats_api.tasks, "request_refresh", family.refreshes.append)
    return family


def login(client, user):
    if user is not None:
        with as_owner():
            client.force_login(user)


def countries(body) -> set[str]:
    return {item["code"] for item in body["countries"]}


# --- API -------------------------------------------------------------------------------------


@pytest.mark.parametrize("actor", ACTORS)
def test_api_shows_bobs_territories_from_the_trips_the_caller_sees(client, stats, actor):
    user = getattr(stats, actor)
    login(client, user)
    response = client.get(URL, {"person_id": stats.bob.person_id})
    if actor == "anon":
        assert response.status_code == 401
        return
    if actor == "ivan":
        assert response.status_code in (401, 403)
        return
    assert response.status_code == 200
    body = response.json()
    assert countries(body) == countries_of(SEES[actor])
    assert body["counts"]["country"] == len(countries_of(SEES[actor]))
    assert body["person"] == {"id": stats.bob.person_id, "display_name": "Bob"}
    assert body["pending"] == 0 and body["boundaries_loaded"] is True
    for item in body["countries"]:
        assert item["trip_ids"] and all(
            policy.can_view_trip(user, trip)
            for trip in stats.trips.values()
            if trip.pk in item["trip_ids"]
        )


@pytest.mark.parametrize("actor", ["admin", "alice", "bob", "carol", "victor"])
def test_api_shapes_follow_the_same_rows(client, stats, actor):
    login(client, getattr(stats, actor))
    response = client.get(
        f"{URL}/shapes", {"person_id": stats.bob.person_id, "level": "country"}
    )
    assert response.status_code == 200
    shapes = response.json()
    assert {s["code"] for s in shapes} == countries_of(SEES[actor])
    assert all(s["geometry"]["type"] == "MultiPolygon" and s["trips"] >= 1 for s in shapes)


@pytest.mark.parametrize("actor", ["admin", "bob", "carol", "victor"])
def test_api_a_person_the_caller_cant_see_is_404(client, stats, actor):
    login(client, getattr(stats, actor))
    person = stats.alices_private_person.pk
    assert client.get(URL, {"person_id": person}).status_code == 404
    assert client.get(f"{URL}/shapes", {"person_id": person}).status_code == 404


def test_api_defaults_to_the_callers_own_person_and_filters(client, stats):
    login(client, stats.bob)
    body = client.get(URL).json()
    assert body["person"]["id"] == stats.bob.person_id
    assert countries(body) == countries_of(SEES["bob"])
    # Stops without times count on the trip's first day (2024-05-01); the family trip's route
    # on its leg's day.
    assert 2024 in body["years"]
    in_2024 = client.get(URL, {"year": 2024}).json()
    assert {"XQ", "XF", "XU"} <= countries(in_2024)
    assert countries(client.get(URL, {"year": 1999}).json()) == set()
    stopped = client.get(URL, {"mode": "stopped"}).json()
    assert countries(stopped) == countries_of(SEES["bob"])
    assert client.get(URL, {"mode": "flown"}).status_code == 422


def test_api_stale_trips_ask_their_owner_for_a_refresh(client, stats):
    with as_owner():
        Stop.objects.create(
            trip=stats.trips["family"],
            place=Place.objects.create(
                owner=stats.alice, name="Synthetic new", point=Point(-94.4, 39.0, srid=4326)
            ),
            kind="visit",
            author=stats.alice,
        )
    login(client, stats.carol)
    body = client.get(URL, {"person_id": stats.bob.person_id}).json()
    assert body["pending"] == 1
    assert stats.refreshes == [stats.alice.pk]  # the refresh runs as the trip's owner


def test_api_without_a_linked_person_asks_for_one(client, stats):
    with as_owner():
        stats.carol.person = None
        stats.carol.save(update_fields=["person"])
    login(client, stats.carol)
    assert client.get(URL).status_code == 422


# --- SQL level (travel_app under each actor's context) -----------------------------------------


def _rolled_back(fn) -> bool:
    try:
        with transaction.atomic():
            ok = fn()
            raise _Undo(ok)
    except _Undo as undo:
        return undo.ok
    except DatabaseError:
        return False


class _Undo(Exception):
    def __init__(self, ok):
        self.ok = ok


@pytest.mark.parametrize("actor", ACTORS)
def test_rls_rows_follow_trip_visibility_and_policy_agrees(stats, actor):
    user = getattr(stats, actor)
    set_context(user.pk if user else None)
    for vis, trip in stats.trips.items():
        sees = TerritoryVisit.objects.filter(trip=trip).exists()
        state = TripTerritoryState.objects.filter(trip=trip).exists()
        expected = vis in SEES[actor]
        assert sees is expected and state is expected, (actor, vis)
        assert bool(policy.can_view_trip(user or AnonymousUser(), trip)) is expected


@pytest.mark.parametrize("actor", ACTORS)
def test_rls_only_the_trip_owner_writes_its_rows(stats, actor):
    user = getattr(stats, actor)
    trip = stats.trips["family"]
    set_context(user.pk if user else None)

    def insert():
        TerritoryVisit.objects.create(
            trip=trip,
            person_id=stats.carol.person_id,
            level="country",
            code="XA",
            mode="through",
            first_date=trip.start_date,
            last_date=trip.start_date,
        )
        return True

    def delete():
        return TerritoryVisit.objects.filter(trip=trip)._raw_delete("default") > 0

    def update_state():
        return (
            TripTerritoryState.objects.filter(trip=trip).update(
                fingerprint="0" * 64, computed_at=timezone.now()
            )
            == 1
        )

    owner = actor == "alice"
    assert _rolled_back(insert) is owner
    assert _rolled_back(delete) is owner
    assert _rolled_back(update_state) is owner


def test_rls_the_admin_editing_a_trip_still_cant_write_its_rows(stats):
    """The Admin may edit Alice's family trip, but its statistics are recomputed as Alice."""
    trip = stats.trips["family"]
    set_context(stats.admin.pk)
    assert policy.can_edit_trip_core(stats.admin, trip)
    with as_owner():
        stats.admin.refresh_from_db()
    assert not _rolled_back(
        lambda: TerritoryVisit.objects.filter(trip=trip)._raw_delete("default") > 0
    )
