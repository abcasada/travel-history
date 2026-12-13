"""Rule 13 for the self-hosted Valhalla in code, not configuration alone (delta review M-7,
D-410): every request to VALHALLA_URL (routes, map-matching traces with raw points, status)
goes through a session that ignores environment proxies and follows no redirect, and a
production server refuses a VALHALLA_URL that isn't the compose service or a private address."""

import pytest
import requests

from tests.test_production import production_conf
from travel.core import exposure
from travel.routing import providers

SHAPE = [(-98.0, 38.5, 1_700_000_000), (-97.99, 38.5, 1_700_000_010)]


@pytest.fixture
def sessions(monkeypatch, settings):
    """Every request any requests.Session makes: the session's settings, then refused."""
    settings.VALHALLA_URL = "http://valhalla:8002"
    providers._status_cache.clear()
    seen = []

    def refuse(self, method, url, **kwargs):
        seen.append(
            {
                "url": url,
                "trust_env": self.trust_env,
                "max_redirects": self.max_redirects,
                "allow_redirects": kwargs.get("allow_redirects", True),
            }
        )
        raise requests.ConnectionError("synthetic: no network in tests")

    monkeypatch.setattr(requests.Session, "request", refuse)
    return seen


def _no_proxy_no_redirect(seen):
    assert seen
    for call in seen:
        assert call["url"].startswith("http://valhalla:8002/")
        assert call["trust_env"] is False
        assert call["max_redirects"] == 0 or call["allow_redirects"] is False


def test_a_trace_goes_through_a_session_without_proxies_or_redirects(sessions):
    with pytest.raises(providers.Unavailable):
        providers.valhalla_trace(SHAPE, search_radius=20, gps_accuracy=10)
    _no_proxy_no_redirect(sessions)


def test_routes_and_status_too(sessions):
    with pytest.raises(providers.Unavailable):
        providers.valhalla([(-98.0, 38.5), (-97.9, 38.5)])
    providers.valhalla_provenance()  # best effort: no answer is no version
    _no_proxy_no_redirect(sessions)
    assert any(c["url"].endswith("/status") for c in sessions)


@pytest.mark.parametrize(
    "url",
    [
        "http://valhalla:8002",
        "http://valhalla:8002/",
        "http://10.0.3.4:8002",
        "http://172.18.0.5:8002",
        "http://192.168.1.20:8002",
        "http://[fd00::5]:8002",
    ],
)
def test_production_accepts_the_compose_service_or_a_private_address(url):
    assert exposure.production_problems(production_conf(VALHALLA_URL=url)) == []


@pytest.mark.parametrize(
    "url",
    [
        "https://valhalla1.openstreetmap.de",
        "http://valhalla.example.org:8002",
        "http://8.8.8.8:8002",
        "http://[2606:4700:4700::1111]:8002",
        "ftp://valhalla:8002",
        "http://user:secret@valhalla:8002",
        "",
    ],
)
def test_production_refuses_any_other_valhalla_url(url):
    problems = exposure.production_problems(production_conf(VALHALLA_URL=url))
    assert len(problems) == 1, problems
    assert "VALHALLA_URL" in problems[0]
