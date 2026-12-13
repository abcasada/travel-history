"""Milestone 2.3: the raw-history map's tiles and coverage strip - filters, bounds, aggregation,
timeouts. Who may see what is in tests/permissions/test_history_tiles.py."""

import datetime as dt
import gzip
import os
import random
import time

import pytest
from django.contrib.gis.geos import LineString, Point
from django.db import connection

from tests import mvt
from tests.factories import WICHITA, LocationPointFactory, TimelineSegmentFactory, UserFactory
from tests.helpers import as_owner, rollup_mismatches
from tests.permissions.test_history_tiles import point_count, segment_ids, tile_of
from travel.core.rls import get_context, rls_context
from travel.history import tiles
from travel.history.models import PointSource

pytestmark = pytest.mark.django_db

UTC = dt.UTC
DAY1 = dt.datetime(2025, 3, 1, 18, 0, tzinfo=UTC)
DAY2 = dt.datetime(2025, 3, 2, 3, 0, tzinfo=UTC)  # evening of 1 March in Kansas


@pytest.fixture
def member(client):
    with as_owner():
        user = UserFactory()
        client.force_login(user)
    client.user = user
    return client


def add_points(user, when, n=1, source=PointSource.OWNTRACKS, where=WICHITA):
    with as_owner():
        for i in range(n):
            LocationPointFactory(
                owner=user, ts=when + dt.timedelta(seconds=i), source=source, geom=where
            )


def get_tile(client, z, query="", where=WICHITA, kind="tiles"):
    z, x, y = tile_of(where, z)
    prefix = "history/tiles" if kind == "tiles" else "history/segments/tiles"
    return client.get(f"/api/v1/{prefix}/{z}/{x}/{y}.mvt{query}")


# --- Tiles ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/history/tiles/19/0/0.mvt",  # above the zoom cap
        "/api/v1/history/tiles/3/8/0.mvt",  # outside the grid
        "/api/v1/history/tiles/3/0/8.mvt",
        "/api/v1/history/segments/tiles/4/3/6.mvt",  # segments start at zoom 5
    ],
)
def test_out_of_range_tiles_are_404(member, path):
    assert member.get(path).status_code == 404


def test_date_filter_selects_points(member):
    add_points(member.user, DAY1, 3)
    add_points(member.user, DAY1 + dt.timedelta(days=10), 2)
    assert point_count(get_tile(member, 6).content) == 5
    query = "?from=2025-03-01T00:00:00Z&to=2025-03-02T00:00:00Z"
    assert point_count(get_tile(member, 6, query).content) == 3
    query = "?from=2025-03-05T00:00:00%2B00:00"
    assert point_count(get_tile(member, 6, query).content) == 2


def test_cache_buster_is_ignored(member):
    """The map appends `rev=` (latest import) so new data isn't hidden by the browser cache."""
    add_points(member.user, DAY1, 2)
    assert point_count(get_tile(member, 6, "?rev=3.17").content) == 2
    assert get_tile(member, 12, "?rev=3.17", kind="segments").status_code == 200


def test_source_filter(member):
    add_points(member.user, DAY1, 3, source=PointSource.OWNTRACKS)
    add_points(member.user, DAY1, 2, source=PointSource.GOOGLE_PATH)
    assert point_count(get_tile(member, 16, "?source=google_path").content) == 2
    assert point_count(get_tile(member, 16, "?source=google_path,owntracks").content) == 5
    assert get_tile(member, 16, "?source=nonsense").status_code == 422


@pytest.mark.parametrize(
    "query",
    [
        "?from=2025-03-01T00:00:00",  # no offset
        "?from=2025-03-02T00:00:00Z&to=2025-03-01T00:00:00Z",  # backwards
        "?from=yesterday",
    ],
)
def test_bad_ranges_are_422(member, query):
    assert get_tile(member, 6, query).status_code == 422


def test_zoomed_in_tile_has_single_points_with_time_and_source(member):
    add_points(member.user, DAY1, 3)
    response = get_tile(member, 16)
    assert response["X-Tile-Aggregated"] == "0"
    features = mvt.decode(response.content)["points"].features
    assert len(features) == 3
    assert {f.properties["n"] for f in features} == {1}
    assert {f.properties["src"] for f in features} == {"owntracks"}
    assert min(f.properties["ts"] for f in features) == int(DAY1.timestamp())


def test_dense_zoomed_in_tile_falls_back_to_cells(member, monkeypatch):
    monkeypatch.setattr(tiles, "MAX_POINTS_PER_TILE", 3)
    add_points(member.user, DAY1, 4)
    response = get_tile(member, 16)
    assert response["X-Tile-Aggregated"] == "1"
    assert [f.properties["n"] for f in mvt.decode(response.content)["points"].features] == [4]


def test_aggregated_tile_is_bounded_and_counts_everything(member):
    """2,000 scattered points in one zoom-9 tile: at most one feature per grid cell, nothing
    dropped, every cell centre inside the tile's grid (plus margin)."""
    z, x, y = tile_of(WICHITA, 9)
    rng = random.Random(9)  # noqa: S311 - synthetic test data
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT ST_XMin(b), ST_YMin(b), ST_XMax(b), ST_YMax(b) "
            "FROM ST_Transform(ST_TileEnvelope(%s, %s, %s), 4326) b",
            [z, x, y],
        )
        x0, y0, x1, y1 = cursor.fetchone()
        for i in range(2000):
            LocationPointFactory(
                owner=member.user,
                ts=DAY1 + dt.timedelta(seconds=i),
                geom=Point(rng.uniform(x0, x1), rng.uniform(y0, y1), srid=4326),
            )
    response = member.get(f"/api/v1/history/tiles/{z}/{x}/{y}.mvt")
    layer = mvt.decode(response.content)["points"]
    assert sum(f.properties["n"] for f in layer.features) == 2000
    assert len(layer.features) <= (tiles.GRID + 2 * tiles.MARGIN_CELLS) ** 2
    for feature in layer.features:
        ((px, py),) = feature.points()
        assert -tiles.BUFFER <= px < tiles.EXTENT + tiles.BUFFER
        assert -tiles.BUFFER <= py < tiles.EXTENT + tiles.BUFFER
    assert len({tuple(f.points()[0]) for f in layer.features}) == len(layer.features)


def test_tiles_are_private_and_gzipped_on_request(member):
    add_points(member.user, DAY1, 3)
    response = get_tile(member, 6, "", WICHITA)
    plain = response.content
    z, x, y = tile_of(WICHITA, 6)
    zipped = member.get(f"/api/v1/history/tiles/{z}/{x}/{y}.mvt", HTTP_ACCEPT_ENCODING="gzip")
    assert zipped["Content-Encoding"] == "gzip"
    assert gzip.decompress(zipped.content) == plain
    assert zipped["Cache-Control"] == "private, max-age=300"  # kept (M-8, D-410)


def test_empty_tile_is_an_empty_body(member):
    response = get_tile(member, 6)
    assert response.status_code == 200
    assert response.content == b""


def test_segments_tile_shows_current_versions_in_range(member):
    with as_owner():
        line = LineString((WICHITA.x, WICHITA.y), (WICHITA.x + 0.02, WICHITA.y + 0.01))
        march = TimelineSegmentFactory(
            owner=member.user, kind="path", geom=line, start_utc=DAY1, end_utc=DAY2
        )
        old = TimelineSegmentFactory(
            owner=member.user,
            kind="visit",
            start_utc=DAY1,
            end_utc=DAY2,
            is_current=False,
        )
        later = TimelineSegmentFactory(
            owner=member.user,
            kind="activity",
            activity_type="CYCLING",
            geom=line,
            start_utc=DAY1 + dt.timedelta(days=30),
            end_utc=DAY2 + dt.timedelta(days=30),
        )
    response = get_tile(member, 12, kind="segments")
    assert segment_ids(response.content) == {march.pk, later.pk}
    assert old.pk not in segment_ids(response.content)
    query = "?from=2025-03-01T00:00:00Z&to=2025-03-10T00:00:00Z"
    assert segment_ids(get_tile(member, 12, query, kind="segments").content) == {march.pk}
    features = mvt.decode(get_tile(member, 12, kind="segments").content)["segments"].features
    cycling = next(f for f in features if f.properties["id"] == later.pk)
    assert cycling.type == 2  # a line
    assert cycling.properties["activity"] == "CYCLING"
    assert cycling.properties["t0"] == int((DAY1 + dt.timedelta(days=30)).timestamp())


def test_dense_segments_tile_merges_instead_of_dropping(member, monkeypatch):
    """Over the cap, coinciding segments become one feature with their number; none is lost."""
    monkeypatch.setattr(tiles, "MAX_SEGMENTS_PER_TILE", 2)
    line = LineString((WICHITA.x, WICHITA.y), (WICHITA.x + 0.02, WICHITA.y + 0.01))
    with as_owner():
        for i in range(3):
            TimelineSegmentFactory(
                owner=member.user,
                kind="path",
                geom=line,
                start_utc=DAY1 + dt.timedelta(hours=i),
                end_utc=DAY1 + dt.timedelta(hours=i, minutes=30),
            )
        TimelineSegmentFactory(owner=member.user, kind="visit", start_utc=DAY2, end_utc=DAY2)
    response = get_tile(member, 12, kind="segments")
    assert response["X-Tile-Aggregated"] == "1"
    assert "X-Tile-Truncated" not in response
    features = mvt.decode(response.content)["segments"].features
    by_kind = {f.properties["kind"]: f.properties for f in features}
    assert len(features) == 2
    assert by_kind["path"]["n"] == 3
    assert by_kind["path"]["t0"] == int(DAY1.timestamp())
    assert by_kind["visit"]["n"] == 1
    assert "id" not in by_kind["path"]


def test_merged_segments_are_capped_most_travelled_first(member, monkeypatch):
    monkeypatch.setattr(tiles, "MAX_SEGMENTS_PER_TILE", 0)
    monkeypatch.setattr(tiles, "MAX_SEGMENT_FEATURES", 1)
    with as_owner():
        for i, n in enumerate([1, 2]):
            for j in range(n):
                TimelineSegmentFactory(
                    owner=member.user,
                    kind="path",
                    geom=LineString(
                        (WICHITA.x, WICHITA.y), (WICHITA.x + 0.03 * (i + 1), WICHITA.y)
                    ),
                    start_utc=DAY1 + dt.timedelta(hours=i * 3 + j),
                    end_utc=DAY1 + dt.timedelta(hours=i * 3 + j, minutes=30),
                )
    response = get_tile(member, 12, kind="segments")
    assert response["X-Tile-Truncated"] == "1"
    assert [f.properties["n"] for f in mvt.decode(response.content)["segments"].features] == [2]


def test_segment_keys_find_exactly_the_overlapping_segments(member):
    """Random points and lines of every size: the key lookup (ranges + ancestors) returns the
    same segments as a plain bounding-box test against the tile and its margin, at every zoom."""
    rng = random.Random(11)  # noqa: S311 - synthetic test data
    with as_owner():
        for i in range(150):
            size = rng.choice([0, 0.0005, 0.01, 0.3, 3, 40])
            x0 = WICHITA.x + rng.uniform(-1, 1) * rng.choice([0.01, 0.2, 2])
            y0 = WICHITA.y + rng.uniform(-1, 1) * rng.choice([0.01, 0.2, 2])
            geom = (
                Point(x0, y0, srid=4326)
                if size == 0
                else LineString((x0, y0), (x0 + size * rng.uniform(-1, 1), y0 + size / 2))
            )
            TimelineSegmentFactory(
                owner=member.user,
                kind="visit" if size == 0 else "path",
                geom=geom,
                start_utc=DAY1 + dt.timedelta(hours=i),
                end_utc=DAY1 + dt.timedelta(hours=i, minutes=20),
            )
    for z in (5, 8, 11, 14, 18):
        zz, x, y = tile_of(WICHITA, z)
        with rls_context(member.user.pk):
            found = segment_ids(tiles.segments_tile(zz, x, y).data)
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT s.id FROM history_timelinesegment s WHERE s.is_current AND"
                    " s.geom && ST_Transform(ST_TileEnvelope(%s, %s, %s, margin => %s), 4326)"
                    " AND ST_AsMVTGeom(ST_Simplify(ST_Transform(s.geom, 3857),"
                    " (ST_XMax(ST_TileEnvelope(%s, %s, %s)) - ST_XMin(ST_TileEnvelope(%s, %s, %s)))"
                    " / 4096), ST_TileEnvelope(%s, %s, %s), 4096, %s, true) IS NOT NULL",
                    [zz, x, y, tiles.MARGIN, zz, x, y, zz, x, y, zz, x, y, tiles.BUFFER],
                )
                expected = {row[0] for row in cursor.fetchall()}
        assert found == expected, z
        assert expected or z > 11


def test_extent_key_is_the_smallest_enclosing_tile(member):
    with connection.cursor() as cursor:
        for z in (0, 3, 9, 15, 20):
            zz, x, y = tile_of(WICHITA, z)
            cursor.execute(
                "SELECT app.extent_key(ST_Buffer(ST_Transform(ST_TileEnvelope(%s, %s, %s), 4326),"
                " -1e-9))",
                [zz, x, y],
            )
            assert cursor.fetchone()[0] == tiles.segment_key(zz, x, y)
        cursor.execute("SELECT app.extent_key(ST_MakeLine(ST_Point(-1, 1), ST_Point(1, 1)))")
        assert cursor.fetchone()[0] == tiles.segment_key(0, 0, 0)  # crosses the meridian
        cursor.execute("SELECT app.extent_key('POINT EMPTY'::geometry)")
        assert cursor.fetchone()[0] is None


def test_slow_tile_query_times_out_without_breaking_the_request(member, monkeypatch):
    monkeypatch.setattr(tiles, "TIMEOUT_MS", 50)
    with rls_context(member.user.pk):
        with pytest.raises(tiles.TileTimeout):
            tiles._run("SELECT pg_sleep(0.5)", {})
        # Only the savepoint rolled back: the RLS context and the old timeout are intact.
        assert get_context() == (member.user.pk, "")
        with connection.cursor() as cursor:
            cursor.execute("SHOW statement_timeout")
            assert cursor.fetchone()[0] != "50ms"


def test_timeout_becomes_503(member, monkeypatch):
    def slow(*args, **kwargs):
        raise tiles.TileTimeout

    monkeypatch.setattr(tiles, "points_tile", slow)
    response = get_tile(member, 6)
    assert response.status_code == 503
    assert response["Retry-After"]


# --- Coverage ------------------------------------------------------------------------------


def coverage(client, first="2025-02-01", last="2025-03-31", tz="America/Chicago"):
    return client.get(f"/api/v1/history/coverage?from={first}&to={last}&tz={tz}")


def test_coverage_buckets_by_local_day(member):
    add_points(member.user, DAY1, 2)
    add_points(member.user, DAY2, 3)  # 21:00 on 1 March in Chicago
    add_points(member.user, DAY1 + dt.timedelta(days=5), 1)
    body = coverage(member).json()
    assert body["days"] == [
        {"day": "2025-03-01", "points": 5, "segments": 0},
        {"day": "2025-03-06", "points": 1, "segments": 0},
    ]
    assert body["first_day"] == "2025-03-01"
    assert body["last_day"] == "2025-03-06"
    utc = coverage(member, tz="UTC").json()
    assert [d["day"] for d in utc["days"]] == ["2025-03-01", "2025-03-02", "2025-03-06"]


def test_coverage_counts_a_segment_on_every_day_it_touches(member):
    with as_owner():
        TimelineSegmentFactory(
            owner=member.user,
            start_utc=dt.datetime(2025, 3, 10, 23, 0, tzinfo=UTC),  # 18:00 local
            end_utc=dt.datetime(2025, 3, 12, 14, 0, tzinfo=UTC),  # 09:00 local
        )
    body = coverage(member).json()
    assert [(d["day"], d["segments"]) for d in body["days"]] == [
        ("2025-03-10", 1),
        ("2025-03-11", 1),
        ("2025-03-12", 1),
    ]
    clipped = coverage(member, first="2025-03-11", last="2025-03-11").json()
    assert [(d["day"], d["segments"]) for d in clipped["days"]] == [("2025-03-11", 1)]


@pytest.mark.parametrize(
    "first,last,tz",
    [
        ("2024-01-01", "2025-03-01", "UTC"),  # more than 400 days
        ("2025-03-02", "2025-03-01", "UTC"),  # backwards
        ("2025-03-01", "2025-03-02", "Mars/Olympus"),
        ("2025-03-01", "2025-03-02", "../../etc/passwd"),
    ],
)
def test_coverage_rejects_bad_requests(member, first, last, tz):
    assert coverage(member, first, last, tz).status_code == 422


def test_coverage_without_history(member):
    assert coverage(member).json() == {"first_day": None, "last_day": None, "days": []}


# --- Timings on synthetic data (PLAN.md resource budget) ------------------------------------

BENCH_POINTS = int(os.environ.get("TILE_BENCH_POINTS", "300000"))


@pytest.mark.slow
def test_tile_timings_on_synthetic_history(member, capsys):
    """A year of synthetic tracking (a random walk around Wichita) for one user, plus another
    user's points in the same place. Prints timings and sizes; fails only if a tile is far over
    budget. Set TILE_BENCH_POINTS for a bigger run."""
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO history_locationpoint (owner_id, ts, geom, source, received_at)
            SELECT %(owner)s,
                   timestamptz '2025-01-01 00:00Z' + make_interval(secs => g * 60),
                   ST_SetSRID(ST_Point(%(lon)s + 0.6 * sin(g / 5000.0) + random() * 0.05,
                                       %(lat)s + 0.4 * cos(g / 7000.0) + random() * 0.05), 4326),
                   'owntracks', now()
              FROM generate_series(1, %(n)s) g
            """,
            {"owner": member.user.pk, "lon": WICHITA.x, "lat": WICHITA.y, "n": BENCH_POINTS},
        )
        other = UserFactory()
        cursor.execute(
            """
            INSERT INTO history_locationpoint (owner_id, ts, geom, source, received_at)
            SELECT %s, timestamptz '2025-01-01 00:00Z' + make_interval(secs => g * 60),
                   ST_SetSRID(ST_Point(%s, %s), 4326), 'owntracks', now()
              FROM generate_series(1, 50000) g
            """,
            [other.pk, WICHITA.x, WICHITA.y],
        )
        cursor.execute("ANALYZE history_locationpoint")
        # Timeline segments along the same walk: one 30-minute path every 3 hours.
        cursor.execute(
            """
            INSERT INTO history_timelinesegment (
                owner_id, lineage_id, version, is_current, kind, start_utc, end_utc,
                hierarchy_level, place_id, semantic_type, activity_type, geom, data,
                fingerprint, edited_in_app, created_at)
            SELECT %(owner)s, gen_random_uuid(), 1, true, 'path',
                   timestamptz '2025-01-01 00:00Z' + make_interval(hours => g * 3),
                   timestamptz '2025-01-01 00:30Z' + make_interval(hours => g * 3),
                   0, '', '', '',
                   ST_SetSRID(ST_MakeLine(
                     ST_Point(%(lon)s + 0.6 * sin(g * 180 / 5000.0),
                              %(lat)s + 0.4 * cos(g * 180 / 7000.0)),
                     ST_Point(%(lon)s + 0.6 * sin((g * 180 + 30) / 5000.0) + 0.01,
                              %(lat)s + 0.4 * cos((g * 180 + 30) / 7000.0))), 4326),
                   '{}'::jsonb, md5(g::text) || md5(g::text), false, now()
              FROM generate_series(1, %(n)s / 180) g
            """,
            {"owner": member.user.pk, "lon": WICHITA.x, "lat": WICHITA.y, "n": BENCH_POINTS},
        )
        cursor.execute("ANALYZE history_locationpoint")
        cursor.execute("ANALYZE history_timelinesegment")
    on_walk = Point(WICHITA.x, WICHITA.y + 0.4, srid=4326)  # where the walk passes often
    results = []

    def timed(label, fetch):
        started = time.perf_counter()
        response = fetch()
        elapsed = time.perf_counter() - started
        assert response.status_code == 200
        is_tile = response["Content-Type"] == "application/vnd.mapbox-vector-tile"
        count = point_count(response.content) if is_tile else 0
        results.append((label, elapsed, len(response.content), count))

    for z in (2, 6, 10, 13, 16):
        timed(z, lambda z=z: get_tile(member, z, "", on_walk))
    month = "?from=2025-06-01T00:00:00Z&to=2025-07-01T00:00:00Z"
    timed("6/month", lambda: get_tile(member, 6, month, on_walk))
    for z in (5, 9, 13):
        timed(f"{z}/segments", lambda z=z: get_tile(member, z, "", on_walk, kind="segments"))
    timed("coverage/yr", lambda: coverage(member, "2025-01-01", "2025-12-31", "UTC"))
    with capsys.disabled():
        print(f"\ntile timings, {BENCH_POINTS} points:")
        for label, elapsed, size, count in results:
            print(f"  {label}: {elapsed * 1000:.0f} ms, {size / 1024:.1f} KiB, n={count}")
    for label, elapsed, size, _count in results:
        assert elapsed < 10, f"{label} took {elapsed:.1f}s"
        assert size < 512 * 1024, f"{label} is {size} bytes"
    assert results[0][3] == BENCH_POINTS  # the whole world at z2: every own point, no others


def test_point_keys_match_tile_ranges(member):
    """app.tile_key() (SQL) and tiles.key_range() (Python) agree on the bit layout: a point's
    key lies in the range of the tile it falls in, at every zoom."""
    rng = random.Random(20)  # noqa: S311 - synthetic test data
    where = [Point(rng.uniform(-179.9, 179.9), rng.uniform(-84, 84), srid=4326) for _ in range(40)]
    where += [Point(0.0001, 0.0001, srid=4326), Point(-179.99, 84.9, srid=4326), WICHITA]
    with connection.cursor() as cursor:
        for point in where:
            cursor.execute("SELECT app.tile_key(%s::geometry)", [point.ewkt])
            (key,) = cursor.fetchone()
            for z in (0, 1, 5, 9, 14, 18, 20):
                lo, hi = tiles.key_range(*tile_of(point, z))
                assert lo <= key < hi, (point.coords, z)


# --- Roll-up (history migration 0010) --------------------------------------------------------

RANGES = {
    "all": (None, None),
    "local days": (
        dt.datetime(2024, 12, 31, 6, tzinfo=UTC),  # midnight in Kansas: partial UTC days
        dt.datetime(2026, 2, 3, 6, tzinfo=UTC),
    ),
    "whole years": (dt.datetime(2025, 1, 1, tzinfo=UTC), dt.datetime(2026, 1, 1, tzinfo=UTC)),
    "within a day": (DAY1 - dt.timedelta(hours=2), DAY1 + dt.timedelta(hours=3)),
    "from only": (DAY1 + dt.timedelta(minutes=7), None),
    "to only": (None, DAY2 + dt.timedelta(days=200, minutes=1)),
}


@pytest.fixture
def scattered(member):
    """600 points over three years, two sources and a few hundred kilometres."""
    rng = random.Random(5)  # noqa: S311 - synthetic test data
    with as_owner():
        for i in range(600):
            LocationPointFactory(
                owner=member.user,
                ts=DAY1 + dt.timedelta(days=rng.uniform(-400, 400), seconds=i),
                source=rng.choice([PointSource.OWNTRACKS, PointSource.GOOGLE_RAW]),
                geom=Point(
                    WICHITA.x + rng.gauss(0, 0.5) * rng.choice([0.001, 0.05, 1]),
                    WICHITA.y + rng.gauss(0, 0.5) * rng.choice([0.001, 0.05, 1]),
                    srid=4326,
                ),
            )
    return member


@pytest.mark.parametrize("label", sorted(RANGES))
@pytest.mark.parametrize("z", [0, 5, 9, 13, 16])
def test_rollup_cells_equal_counting_raw_points(scattered, monkeypatch, label, z):
    """Whatever the zoom and date range, the roll-up (plus raw points for partial days) gives
    exactly the cells and counts that counting the raw points does."""
    monkeypatch.setattr(tiles, "MAX_POINTS_PER_TILE", 0)  # z16 aggregates too
    start, end = RANGES[label]

    def cells(sources=None):
        with rls_context(scattered.user.pk):
            tile = tiles.points_tile(*tile_of(WICHITA, z), start=start, end=end, sources=sources)
        layer = mvt.decode(tile.data).get("points")
        return sorted((f.points()[0], f.properties["n"]) for f in layer.features) if layer else []

    rolled, rolled_source = cells(), cells(["google_raw"])
    monkeypatch.setattr(tiles, "USE_ROLLUP", False)
    assert rolled == cells()
    assert rolled_source == cells(["google_raw"])
    if label == "all":
        assert sum(n for _, n in rolled) > 0


def test_rollup_follows_inserts_duplicates_and_deletes(member):
    """The triggers keep the roll-up equal to the raw points as travel_app: a re-sent batch adds
    nothing, deleting points subtracts them, and emptied rows disappear."""
    sql = """
        INSERT INTO history_locationpoint (owner_id, ts, geom, source, received_at)
        SELECT %s, timestamptz '2025-03-01 00:00Z' + make_interval(mins => g * 37),
               ST_SetSRID(ST_Point(%s + g * 0.003, %s), 4326), 'owntracks', now()
          FROM generate_series(1, 200) g
        ON CONFLICT ON CONSTRAINT point_dedupe DO NOTHING
    """
    args = [member.user.pk, WICHITA.x, WICHITA.y]
    with rls_context(member.user.pk), connection.cursor() as cursor:
        cursor.execute(sql, args)
        assert cursor.rowcount == 200
        cursor.execute(sql, args)  # the same batch again: all duplicates
        assert cursor.rowcount == 0
        assert rollup_mismatches([member.user.pk]) == []
        cursor.execute(
            "SELECT sum(n) FROM history_pointrollup WHERE level = 20 AND grain = %s",
            [tiles.GRAIN_YEAR],
        )
        assert cursor.fetchone()[0] == 200
        cursor.execute("DELETE FROM history_locationpoint WHERE ts < '2025-03-02'")
        assert cursor.rowcount > 0
        assert rollup_mismatches([member.user.pk]) == []
        cursor.execute("DELETE FROM history_locationpoint")
        cursor.execute("SELECT count(*) FROM history_pointrollup")
        assert cursor.fetchone()[0] == 0


def test_rollup_levels_match_the_migration(member):
    add_points(member.user, DAY1)
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT array_agg(DISTINCT level ORDER BY level), array_agg(DISTINCT grain ORDER BY"
            " grain) FROM history_pointrollup WHERE owner_id = %s",
            [member.user.pk],
        )
        levels, grains = cursor.fetchone()
    assert tuple(levels) == (0, *tiles.ROLLUP_LEVELS)  # level 0: the hourly rows
    assert grains == [tiles.GRAIN_DAY, tiles.GRAIN_YEAR, tiles.GRAIN_HOUR]


def d(*args):
    return dt.date(*args)


def t(*args):
    return dt.datetime(*args, tzinfo=UTC)


@pytest.mark.parametrize(
    ("start", "end", "years", "days", "raw"),
    [
        (None, None, (None, None), [], []),
        (t(2025, 1, 1), t(2026, 1, 1), (d(2025, 1, 1), d(2026, 1, 1)), [], []),
        (
            t(2024, 12, 31, 6),
            t(2026, 2, 3, 6),
            (d(2025, 1, 1), d(2026, 1, 1)),
            [(d(2026, 1, 1), d(2026, 2, 3))],
            [(t(2024, 12, 31, 6), t(2025, 1, 1)), (t(2026, 2, 3), t(2026, 2, 3, 6))],
        ),
        (
            t(2025, 3, 1, 6),
            t(2025, 4, 1, 6),
            None,
            [(d(2025, 3, 2), d(2025, 4, 1))],
            [(t(2025, 3, 1, 6), t(2025, 3, 2)), (t(2025, 4, 1), t(2025, 4, 1, 6))],
        ),
        (t(2025, 3, 1, 6), t(2025, 3, 1, 9), None, [], [(t(2025, 3, 1, 6), t(2025, 3, 1, 9))]),
        (t(2025, 3, 1, 6), t(2025, 3, 2, 3), None, [], [(t(2025, 3, 1, 6), t(2025, 3, 2, 3))]),
        (
            t(2025, 6, 1),
            None,
            (d(2026, 1, 1), None),
            [(d(2025, 6, 1), d(2026, 1, 1))],
            [],
        ),
        (
            None,
            t(2025, 6, 1, 12),
            (None, d(2025, 1, 1)),
            [(d(2025, 1, 1), d(2025, 6, 1))],
            [(t(2025, 6, 1), t(2025, 6, 1, 12))],
        ),
    ],
)
def test_split_range(start, end, years, days, raw):
    assert tiles.split_range(start, end) == tiles.TimeParts(years, days, raw)


def test_key_ranges_cover_the_margin():
    z, x, y = 10, 300, 400
    ranges = tiles.key_ranges(z, x, y)
    assert tiles.key_range(z, x, y)[0] >= ranges[0][0]
    # The neighbours' sub-tiles next to the shared edge are covered, the far ones are not.
    inside = lambda key: any(lo <= key < hi for lo, hi in ranges)  # noqa: E731
    sub = z + tiles.NEIGHBOUR_DEPTH
    s = 2**tiles.NEIGHBOUR_DEPTH
    assert inside(tiles.key_range(sub, (x + 1) * s, y * s + 1)[0])  # east, adjacent column
    assert not inside(tiles.key_range(sub, (x + 1) * s + 1, y * s + 1)[0])  # east, one further
    assert inside(tiles.key_range(sub, x * s - 1, y * s - 1)[0])  # north-west corner
    assert len(ranges) <= 21
    assert tiles.key_ranges(0, 0, 0) == [(0, 1 << 40)]


def test_morton_compact_inverts_the_key(member):
    """app.morton_compact() (SQL lookup table, history migration 0012) recovers x and y."""
    rng = random.Random(12)  # noqa: S311 - synthetic test data
    pairs = [(rng.randrange(2**20), rng.randrange(2**20)) for _ in range(200)] + [(0, 0)]
    pairs.append((2**20 - 1, 2**20 - 1))
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT app.morton_compact(k), app.morton_compact(k >> 1) FROM unnest(%s::bigint[]) k",
            [[tiles.morton(x, y) for x, y in pairs]],
        )
        assert cursor.fetchall() == pairs


def test_margin_cells_are_the_drawn_ring():
    depth, cells = tiles._margin_cells(10, 300, 400, 17)
    assert depth == tiles.MARGIN_CELLS
    assert len(cells) == (tiles.GRID + 2 * depth) ** 2 - tiles.GRID**2
    assert tiles._margin_cells(0, 0, 0, 7) == (tiles.MARGIN_CELLS, [])  # nothing beyond the world
    assert tiles._margin_cells(18, 5, 5, 20)[0] == 0  # 1024-unit cells: centres beyond the buffer


@pytest.mark.parametrize("tz", ["America/Chicago", "Asia/Kolkata", "Australia/Lord_Howe", "UTC"])
def test_coverage_from_hourly_rollup_equals_counting_points(scattered, monkeypatch, tz):
    """Whole-hour zones sum the roll-up's hourly rows; half-hour zones (Kolkata, Lord Howe's
    30-minute DST) count points. Either way the days and counts are what counting gives."""
    zone = tiles.ZoneInfo(tz)
    with rls_context(scattered.user.pk):
        rolled = tiles.coverage(dt.date(2024, 11, 1), dt.date(2025, 11, 30), zone)
        monkeypatch.setattr(tiles, "USE_ROLLUP", False)
        assert tiles.coverage(dt.date(2024, 11, 1), dt.date(2025, 11, 30), zone) == rolled
    assert sum(d.points for d in rolled.days) > 100
