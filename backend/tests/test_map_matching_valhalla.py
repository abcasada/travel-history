"""Map matching against the real self-hosted Valhalla (Kansas extract; work-order item 24,
D-270). Slow, and skipped cleanly when the service isn't reachable. The synthetic drive is
Valhalla's own route between two Kansas towns, densified to ~12 m, timed at 25 m/s and
jittered by up to ~8 m (deterministically): no real history is involved."""

import itertools
import math
import random
import time

import pytest
import requests
from django.conf import settings

from travel.routing import matching, providers
from travel.routing.coverage import in_valhalla_coverage

pytestmark = pytest.mark.slow

SALINA = (-97.6114, 38.8403)
ABILENE = (-97.2139, 38.9172)
T0 = 1_700_000_000


def _reachable() -> bool:
    try:
        return requests.get(f"{settings.VALHALLA_URL.rstrip('/')}/status", timeout=3).ok
    except requests.RequestException:
        return False


@pytest.fixture(scope="module")
def valhalla():
    if not _reachable():
        pytest.skip("the shared Valhalla isn't reachable from here")


def synthetic_drive(a, b, *, spacing=12.0, speed=25.0, jitter_m=8.0, seed=24):
    answer, _ = providers.valhalla([a, b])
    line = answer["routes"][0]["geometry"]["coordinates"]
    rng = random.Random(seed)  # noqa: S311 (synthetic jitter, not security)
    points, t = [], float(T0)
    for p, q in itertools.pairwise(line):
        d = matching.metres(p, q)
        steps = max(1, int(d // spacing))
        for k in range(steps):
            f = k / steps
            lon = p[0] + (q[0] - p[0]) * f
            lat = p[1] + (q[1] - p[1]) * f
            dx, dy = rng.uniform(-1, 1) * jitter_m, rng.uniform(-1, 1) * jitter_m
            lon += dx / (111_320 * math.cos(math.radians(lat)))
            lat += dy / 110_540
            points.append((lon, lat, int(t), 10.0))
            t += d / steps / speed
    points.append((line[-1][0], line[-1][1], int(t), 10.0))
    return points, answer["routes"][0]["distance"]


def test_a_synthetic_kansas_drive_matches_to_the_road(valhalla):
    points, road_m = synthetic_drive(SALINA, ABILENE)
    inside = lambda lon, lat: in_valhalla_coverage([(lon, lat)])  # noqa: E731
    started = time.monotonic()
    result = matching.match(points, providers.valhalla_trace, inside=inside, max_shape=800)
    elapsed = time.monotonic() - started
    assert result.windows >= 2  # chunked (800-point windows) and stitched
    assert result.gaps == []
    assert result.matched_points == result.points
    length = sum(matching.metres(p, q) for p, q in itertools.pairwise(result.line))
    assert length == pytest.approx(road_m, rel=0.03)
    raw = sum(matching.metres(p, q) for p, q in itertools.pairwise(points))
    assert raw > length  # the jitter zigzags; the match doesn't
    assert elapsed < 60


def test_points_outside_the_extract_are_not_sent(valhalla, monkeypatch):
    sent = []
    real = providers.valhalla_trace

    def spy(shape, **kw):
        sent.extend(shape)
        return real(shape, **kw)

    points = [(-104.99 + i * 0.0004, 39.74, T0 + i * 2, 10.0) for i in range(50)]  # Colorado
    inside = lambda lon, lat: in_valhalla_coverage([(lon, lat)])  # noqa: E731
    result = matching.match(points, spy, inside=inside)
    assert not result.matched and sent == []
