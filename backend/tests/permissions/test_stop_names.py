"""Offline stop names (work-order item 14a-2, D-170): `GET /reference/reverse` for every actor of
the synthetic family, the codes and "near <town>" name a new place gets on the SYNTHETIC
boundary and gazetteer fixtures, the `geocode_places` backfill, and the SQL side of the new
place columns as the app role (they're covered by the place policies, migration core 0002)."""

import pytest
from django.contrib.gis.geos import Point
from django.core.management import call_command
from django.db import connection

from tests.helpers import as_owner
from tests.permissions.test_trips_api import API, call, login, trip_path
from tests.test_boundaries import load_boundaries
from tests.test_gazetteer import load_gazetteer
from travel.core import ratelimit
from travel.core.rls import rls_context
from travel.geo import api as geo_api
from travel.trips.models import Place, Stop

pytestmark = pytest.mark.django_db(databases=["default", "ratelimit"])

ACTORS = ("admin", "alice", "bob", "carol", "victor", "ivan", "anon")
NEAR_SYNTHVILLE = (-97.41, 37.6)
LABEL = "near Synthville, Kansas, United States"


@pytest.fixture
def geodata():
    load_gazetteer()
    load_boundaries()


def reverse(client, lon=NEAR_SYNTHVILLE[0], lat=NEAR_SYNTHVILLE[1]):
    return call(client, "GET", f"{API}/reference/reverse?lon={lon}&lat={lat}")


# --- API ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("actor", "status"), zip(ACTORS, (200, 200, 200, 200, 200, 401, 401), strict=True)
)
def test_who_may_look_up_a_point(client, scenario, geodata, actor, status):
    if actor != "anon":
        login(client, getattr(scenario, actor))
    response = reverse(client)
    assert response.status_code == status, response.content[:300]
    if status == 200:
        body = response.json()
        assert body["label"] == LABEL
        assert body["country"] == {"code": "US", "name": "Synthetic States"}
        assert body["region"] == {"code": "US-KS", "name": "Kansas"}
        assert body["county"] == {"code": "20901", "name": "Synth County"}
        assert body["place"]["id"] == 9000001
        assert 13_000 < body["place"]["distance_m"] < 14_500


def test_open_sea_has_no_label(client, scenario, geodata):
    login(client, scenario.alice)
    body = reverse(client, -30.0, 0.0).json()
    assert body == {"label": "", "country": None, "region": None, "county": None, "place": None}


@pytest.mark.parametrize(("lon", "lat"), [(181, 0), (0, -91), ("x", 0)])
def test_rejects_points_outside_wgs84(client, scenario, lon, lat):
    login(client, scenario.alice)
    assert reverse(client, lon, lat).status_code == 422


def test_lookups_are_rate_limited_per_user(client, scenario, geodata, monkeypatch):
    monkeypatch.setattr(geo_api, "REVERSE_RATE", ratelimit.Rate(limit=2, period=60))
    login(client, scenario.alice)
    assert [reverse(client).status_code for _ in range(3)] == [200, 200, 429]
    login(client, scenario.bob)  # another user has a bucket of their own
    assert reverse(client).status_code == 200


# --- Naming a new place ------------------------------------------------------------------------


def add_stop(client, f, name: str):
    lon, lat = NEAR_SYNTHVILLE
    body = {"kind": "destination", "place": {"name": name, "lon": lon, "lat": lat}}
    response = call(client, "POST", trip_path(f, "family", "/stops"), body)
    assert response.status_code == 201, response.content
    with as_owner():
        return Place.objects.get(pk=response.json()["place"]["id"])


def test_an_unnamed_new_place_is_named_and_coded(client, scenario, geodata):
    login(client, scenario.alice)
    place = add_stop(client, scenario, "  ")
    assert (place.name, place.source) == (LABEL, Place.Source.GEOCODED)
    assert (place.country_code, place.region_code, place.county_geoid) == ("US", "US-KS", "20901")
    assert place.near_geonames_id == 9000001 and place.geocoded_at is not None
    assert place.geonames_id is None  # the place is near Synthville, not Synthville


def test_a_typed_name_is_kept(client, scenario, geodata):
    login(client, scenario.admin)
    place = add_stop(client, scenario, "Synthetic cabin")
    assert (place.name, place.source) == ("Synthetic cabin", Place.Source.MANUAL)
    assert place.region_code == "US-KS"


def test_without_boundaries_a_place_is_still_saved(client, scenario):
    login(client, scenario.alice)
    place = add_stop(client, scenario, "")
    assert (place.name, place.country_code, place.region_code) == ("", "", "")
    assert place.geocoded_at is not None  # `geocode_places --redo` fills it in later


# --- Backfill ----------------------------------------------------------------------------------


def make_place(owner, name: str, **extra) -> Place:
    with as_owner():
        return Place.objects.create(
            owner=owner, name=name, point=Point(*NEAR_SYNTHVILLE, srid=4326), **extra
        )


def fetch(place: Place) -> Place:
    with as_owner():
        return Place.objects.get(pk=place.pk)


def test_backfill_codes_every_place_and_names_only_unnamed_ones(scenario, geodata):
    f = scenario
    unnamed = make_place(f.bob, "")
    typed = make_place(f.alice, "Synthetic cabin")
    sheet = make_place(f.alice, "")
    with as_owner():
        Stop.objects.create(
            trip=f.trips["family"], place=sheet, kind="visit", author=f.alice, sheet_key="S1"
        )
    call_command("geocode_places")
    unnamed, typed, sheet = fetch(unnamed), fetch(typed), fetch(sheet)
    assert (unnamed.name, unnamed.source, unnamed.region_code) == (
        LABEL,
        Place.Source.GEOCODED,
        "US-KS",
    )
    assert (typed.name, typed.county_geoid) == ("Synthetic cabin", "20901")
    assert (sheet.name, sheet.near_geonames_id) == ("", 9000001)  # the sheet owns its name
    # The scenario's own places are done too, as their owner.
    assert fetch(f.family_stop.place).geocoded_at is not None

    # Idempotent: places already done are left alone unless --redo.
    stamp = unnamed.geocoded_at
    call_command("geocode_places")
    assert fetch(unnamed).geocoded_at == stamp
    with as_owner():
        Place.objects.filter(pk=typed.pk).update(region_code="")
    call_command("geocode_places", "--redo", "--user", str(f.alice.pk))
    assert fetch(typed).region_code == "US-KS"
    assert fetch(typed).name == "Synthetic cabin"
    assert fetch(unnamed).geocoded_at == stamp  # Bob's: not this run's user


def test_backfill_refuses_an_unknown_account(scenario):
    with pytest.raises(Exception, match="no active account"):
        call_command("geocode_places", "--user", str(scenario.ivan.pk))


# --- SQL / RLS ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("actor", "allowed"),
    [("admin", False), ("alice", True), ("bob", False), ("carol", False), ("victor", False)],
)
def test_only_the_owner_writes_a_places_codes(scenario, actor, allowed):
    """As `travel_app`: the new columns follow the place's update policy (owner only)."""
    f = scenario
    with rls_context(getattr(f, actor).pk), connection.cursor() as cursor:
        cursor.execute("SELECT current_user")
        assert cursor.fetchone()[0] == "travel_app"
        cursor.execute(
            "UPDATE trips_place SET region_code = 'XS-01', near_geonames_id = 1 WHERE id = %s",
            [f.alice_private_place.pk],
        )
        assert (cursor.rowcount == 1) is allowed
