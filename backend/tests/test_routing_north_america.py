"""North America routing on the desktop (work-order item 48, D-520; docs/valhalla-desktop.md):
the `north-america` coverage polygon, and a Valhalla on another machine failing over quickly
when it is off (short connect timeout, then skipped for a while)."""

import json
import socket
import time

import pytest
import requests

from tests.factories import UserFactory
from tests.helpers import as_owner
from tests.routing_fakes import STATUS, FakeResponse, ors_answer, osrm_answer
from travel.core.rls import set_context
from travel.routing import coverage, providers, services

LIMITER = pytest.mark.django_db(databases=["default", "ratelimit"])

# Public city centres (lon, lat).
WICHITA = (-97.3301, 37.6872)
DENVER = (-104.9903, 39.7392)
MIAMI = (-80.1918, 25.7617)
SEATTLE = (-122.3321, 47.6062)
KEY_WEST = (-81.78, 24.5551)
MONTREAL = (-73.5673, 45.5017)
QUEBEC_CITY = (-71.2080, 46.8139)
VANCOUVER = (-123.1207, 49.2827)
ANCHORAGE = (-149.9003, 61.2181)
FAIRBANKS = (-147.7164, 64.8378)
JUNEAU = (-134.4197, 58.3019)
MEXICO_CITY = (-99.1332, 19.4326)
CANCUN = (-86.8515, 21.1619)
TIJUANA = (-117.0382, 32.5149)
HONOLULU = (-157.8583, 21.3069)

MID_ATLANTIC = (-40.0, 35.0)
GULF_OF_MEXICO = (-90.0, 25.0)
PARIS = (2.3522, 48.8566)
LYON = (4.8357, 45.7640)
HAVANA = (-82.3666, 23.1136)
GUATEMALA_CITY = (-90.5069, 14.6349)
SAN_JUAN_PR = (-66.1057, 18.4655)
NUUK = (-51.72, 64.18)


@pytest.fixture(autouse=True)
def _north_america(settings):
    settings.VALHALLA_COVERAGE = "north-america"


def test_the_polygon_is_valid_and_small():
    path = coverage.coverage_path("north-america")
    assert path.stat().st_size < 60_000
    feature = json.loads(path.read_text())
    assert feature["geometry"]["type"] == "MultiPolygon"
    coverage.valhalla_coverage()  # raises unless a valid (multi)polygon


COVERED = [WICHITA, DENVER, MIAMI, SEATTLE, KEY_WEST, MONTREAL, QUEBEC_CITY, VANCOUVER]
COVERED += [ANCHORAGE, FAIRBANKS, JUNEAU, MEXICO_CITY, CANCUN, TIJUANA, HONOLULU]


@pytest.mark.parametrize("place", COVERED)
def test_lower_48_canada_alaska_mexico_are_covered(place):
    assert coverage.in_valhalla_coverage([place])


@pytest.mark.parametrize(
    "place",
    [MID_ATLANTIC, GULF_OF_MEXICO, PARIS, HAVANA, GUATEMALA_CITY, SAN_JUAN_PR, NUUK],
)
def test_ocean_europe_and_neighbours_are_not(place):
    assert not coverage.in_valhalla_coverage([place])


def test_a_trip_across_the_continent_is_covered_one_leaving_it_is_not():
    assert coverage.in_valhalla_coverage([QUEBEC_CITY, WICHITA, ANCHORAGE, MEXICO_CITY])
    assert not coverage.in_valhalla_coverage([MIAMI, HAVANA])


# --- The chain with the desktop's Valhalla ----------------------------------------------------


@pytest.fixture
def member(db):
    with as_owner():
        user = UserFactory()
    set_context(user.pk)
    return user


@pytest.fixture
def desktop(fake, settings):
    """`fake` with the north-america polygon, a LAN VALHALLA_URL and an ORS key (FOSSGIS allows
    one request a second, too few for a test that falls back twice)."""
    settings.VALHALLA_COVERAGE = "north-america"
    settings.VALHALLA_URL = "http://192.168.1.23:8002"
    settings.ORS_API_KEY = "synthetic-key"
    return fake


@LIMITER
@pytest.mark.parametrize(
    "waypoints",
    [[WICHITA, DENVER], [MONTREAL, QUEBEC_CITY], [ANCHORAGE, FAIRBANKS], [MEXICO_CITY, CANCUN]],
)
def test_inside_north_america_routes_go_to_the_desktop(desktop, member, waypoints):
    rec = desktop({"192.168.1.23:8002/route": FakeResponse(200, osrm_answer()), "/status": STATUS})
    assert services.propose_route(member, waypoints)["provenance"]["engine"] == "valhalla"
    assert rec.urls()[0] == "http://192.168.1.23:8002/route"
    assert not any("ors.invalid" in u for u in rec.urls())


@LIMITER
@pytest.mark.parametrize("waypoints", [[PARIS, LYON], [MIAMI, HAVANA], [MID_ATLANTIC, MIAMI]])
def test_outside_it_the_desktop_is_never_asked(desktop, member, waypoints):
    rec = desktop({"ors.invalid": FakeResponse(200, ors_answer())})
    assert services.propose_route(member, waypoints)["provenance"]["engine"] == "ors"
    assert not any("192.168.1.23" in u for u in rec.urls())


@LIMITER
def test_desktop_off_falls_back_then_is_skipped_for_a_while(desktop, member, settings):
    settings.VALHALLA_RETRY_SECONDS = 60
    rec = desktop(
        {
            "192.168.1.23:8002/route": requests.ConnectTimeout("synthetic: desktop asleep"),
            "ors.invalid": FakeResponse(200, ors_answer()),
        }
    )
    assert services.propose_route(member, [WICHITA, DENVER])["provenance"]["engine"] == "ors"
    assert services.propose_route(member, [MONTREAL, QUEBEC_CITY])["provenance"]["engine"] == "ors"
    desktop_calls = [u for u in rec.urls() if "192.168.1.23" in u]
    assert desktop_calls == ["http://192.168.1.23:8002/route"]  # the second skipped it


@LIMITER
def test_after_the_pause_the_desktop_is_asked_again(desktop, member, settings):
    settings.VALHALLA_RETRY_SECONDS = 0
    rec = desktop(
        {
            "192.168.1.23:8002/route": [
                requests.ConnectionError("synthetic: refused"),
                FakeResponse(200, osrm_answer()),
            ],
            "/status": STATUS,
            "ors.invalid": FakeResponse(200, ors_answer()),
        }
    )
    assert services.propose_route(member, [WICHITA, DENVER])["provenance"]["engine"] == "ors"
    assert services.propose_route(member, [MONTREAL, QUEBEC_CITY])["provenance"]["engine"] == (
        "valhalla"
    )
    assert len([u for u in rec.urls() if u.endswith("8002/route")]) == 2


@LIMITER
def test_a_slow_answer_is_not_a_missing_desktop(desktop, member, settings):
    settings.VALHALLA_RETRY_SECONDS = 60
    rec = desktop(
        {
            "192.168.1.23:8002/route": [
                requests.ReadTimeout("synthetic: slow"),
                FakeResponse(200, osrm_answer()),
            ],
            "/status": STATUS,
            "ors.invalid": FakeResponse(200, ors_answer()),
        }
    )
    assert services.propose_route(member, [WICHITA, DENVER])["provenance"]["engine"] == "ors"
    assert services.propose_route(member, [MONTREAL, QUEBEC_CITY])["provenance"]["engine"] == (
        "valhalla"
    )
    assert len([u for u in rec.urls() if u.endswith("8002/route")]) == 2


# --- Timeouts on the wire --------------------------------------------------------------------


def test_connecting_gets_the_short_timeout_reading_the_long_one(monkeypatch, settings):
    settings.VALHALLA_URL = "http://192.168.1.23:8002"
    settings.VALHALLA_CONNECT_TIMEOUT = 3.0
    settings.ROUTING_TIMEOUT = 15.0
    settings.MAP_MATCH_TIMEOUT = 120.0
    providers._status_cache.clear()
    seen = []

    def refuse(self, method, url, **kwargs):
        seen.append((url.rsplit("/", 1)[-1], kwargs["timeout"]))
        raise requests.ConnectionError("synthetic: no network in tests")

    monkeypatch.setattr(requests.Session, "request", refuse)
    with pytest.raises(providers.Unavailable):
        providers.valhalla([WICHITA, DENVER])
    providers.reset_valhalla_backoff()
    with pytest.raises(providers.Unavailable):
        providers.valhalla_trace(
            [(-98.0, 38.5, 1_700_000_000), (-97.99, 38.5, 1_700_000_010)],
            search_radius=20,
            gps_accuracy=10,
        )
    providers.valhalla_provenance()
    assert seen == [("route", (3.0, 15.0)), ("trace_route", (3.0, 120.0)), ("status", (3.0, 5.0))]


def test_a_refused_connection_fails_over_at_once(settings):
    """A real socket: the desktop is on but nothing listens on the port."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]  # closed again when the block ends: nothing listens
    settings.VALHALLA_URL = f"http://127.0.0.1:{port}"
    started = time.monotonic()
    with pytest.raises(providers.Unavailable):
        providers.valhalla([WICHITA, DENVER])
    assert time.monotonic() - started < 2
