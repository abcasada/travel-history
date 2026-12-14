"""The public renderer (permissions.md §6.5; items 38 and 39, D-420, D-440): when pages answer
at all (D-96, D-105: only once the scope is `all`, never on a DEBUG server's public host names),
the headers they carry, no cookies, rate limits, which address shows which page, the map's
script and data, and indexing."""

import json

import pytest
from django.contrib.gis.geos import LineString, MultiLineString, Point

from tests.factories import LegFactory, RouteFactory, TripFactory, user_with_person
from tests.helpers import as_owner
from travel.accounts.models import PublicProfile
from travel.public import builder
from travel.trips.models import Trip

pytestmark = pytest.mark.django_db(databases=["default", "ratelimit"])

PUBLIC_HOST = "travel.example.test"


@pytest.fixture
def published(settings):
    settings.TRAVEL_PUBLIC_SHARING = True
    settings.TRAVEL_PUBLIC_SCOPE = "all"
    settings.TRAVEL_PUBLIC_HOSTS = [PUBLIC_HOST]
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, PUBLIC_HOST]
    with as_owner():
        alice = user_with_person(display_name="Alice")
        trip = TripFactory(owner=alice, visibility="public", public_mode="unlisted", title="Pub")
        leg = LegFactory(trip=trip, author=alice, sequence=1)
        route = RouteFactory(
            leg=leg,
            created_by=alice,
            geom=MultiLineString(
                LineString(Point(-97, 37.7), Point(-96, 37.7), srid=4326), srid=4326
            ),
        )
        leg.current_route = route
        leg.save(update_fields=["current_route"])
    builder.process_queue()
    return alice, trip


def page(client, trip, **extra):
    return client.get(f"/t/{trip.public_slug}", **extra)


# --- When pages answer ---------------------------------------------------------------------------


def test_scope_all_answers(client, published):
    _alice, trip = published
    assert page(client, trip).status_code == 200
    assert page(client, trip, HTTP_HOST=PUBLIC_HOST).status_code == 200


def test_scope_tracker_answers_nothing(client, published, settings):
    """Before go-live (D-105) the public host reaches only the tracker paths, and a production
    server answers no public page on any host."""
    _alice, trip = published
    settings.TRAVEL_PUBLIC_SCOPE = "tracker"
    assert page(client, trip, HTTP_HOST=PUBLIC_HOST).status_code == 404
    assert page(client, trip).status_code == 404  # e.g. the SSH port-forward to localhost
    map_data = f"/t/{trip.public_slug}/map"
    assert client.get(map_data, HTTP_HOST=PUBLIC_HOST).status_code == 404
    assert client.get(map_data).status_code == 404


def test_sharing_switched_off_answers_nothing(client, published, settings):
    _alice, trip = published
    settings.TRAVEL_PUBLIC_SHARING = False
    assert page(client, trip).status_code == 404
    assert page(client, trip, HTTP_HOST=PUBLIC_HOST).status_code == 404


def test_the_dev_stack_never_answers_a_public_host(client, published, settings):
    """A DEBUG server serves public pages on its own (LAN, localhost) names for development,
    and 404s every path on a public name, whatever the scope (D-96 (6))."""
    _alice, trip = published
    settings.DEBUG = True
    for scope in ("tracker", "all"):
        settings.TRAVEL_PUBLIC_SCOPE = scope
        assert page(client, trip, HTTP_HOST=PUBLIC_HOST).status_code == 404
        assert page(client, trip, HTTP_HOST="localhost").status_code == 200


# --- What a page carries -------------------------------------------------------------------------


def test_headers_noindex_no_script_no_referrer_no_cache(client, published):
    _alice, trip = published
    response = page(client, trip)
    assert response["X-Robots-Tag"] == "noindex, nofollow"
    assert response["Referrer-Policy"] == "no-referrer"
    assert response["Cache-Control"] == "no-store"
    csp = response["Content-Security-Policy"]
    assert "default-src 'none'" in csp and "script-src" not in csp
    assert "frame-ancestors 'none'" in csp
    body = response.content.decode()
    assert '<meta name="robots" content="noindex, nofollow">' in body
    assert "<script" not in body
    assert "<svg" in body  # the route map, drawn without tiles or script


def test_no_cookie_is_read_or_set(client, published):
    """A signed-in visitor's session cookie never reaches the page, and the page sets none."""
    alice, trip = published
    with as_owner():
        client.force_login(alice)
    response = page(client, trip)
    assert response.status_code == 200
    assert not response.cookies
    assert client.get("/api/v1/me").status_code == 200  # the session is untouched


def test_rate_limited_per_address(client, published, settings):
    _alice, trip = published
    settings.PUBLIC_PAGE_RATE_PER_IP = 2
    assert [page(client, trip).status_code for _ in range(3)] == [200, 200, 429]


def test_unknown_and_malformed_addresses(client, published):
    assert client.get("/t/" + "A" * 22).status_code == 404
    assert client.get("/t/short").status_code == 404
    assert client.get("/t/" + "../" * 8).status_code == 404
    assert client.get("/pm/00000000-0000-0000-0000-000000000000/thumb").status_code == 404
    assert client.get("/u/nobody-here").status_code == 404


def test_slugs_are_unguessable(published):
    _alice, trip = published
    slugs = {TripFactory.build().public_slug for _ in range(50)} | {trip.public_slug}
    assert len(slugs) == 51
    assert all(len(s) == 22 and s.replace("-", "").replace("_", "").isalnum() for s in slugs)


def test_listed_trips_are_on_the_profile_unlisted_ones_only_by_link(client, published):
    alice, trip = published
    with as_owner():
        PublicProfile.objects.create(user=alice, slug="synthetic-a", display_name="A", enabled=True)
    profile_trip = f"/u/synthetic-a/{trip.public_slug}"
    assert client.get(profile_trip).status_code == 404  # unlisted
    assert trip.title not in client.get("/u/synthetic-a").content.decode()
    with as_owner():
        Trip.objects.filter(pk=trip.pk).update(public_mode="listed")
    builder.process_queue()
    assert client.get(profile_trip).status_code == 200
    assert trip.title in client.get("/u/synthetic-a").content.decode()
    assert "More trips by A" in page(client, trip).content.decode()
    with as_owner():
        PublicProfile.objects.filter(user=alice).update(enabled=False)
    assert client.get("/u/synthetic-a").status_code == 404
    assert client.get(profile_trip).status_code == 404
    assert page(client, trip).status_code == 200  # the link itself still works


def test_sharing_off_takes_the_page_down_at_once(client, published):
    _alice, trip = published
    with as_owner():
        Trip.objects.filter(pk=trip.pk).update(visibility="family", public_mode="")
    assert page(client, trip).status_code == 404


def test_the_renderer_reads_as_travel_public():
    """Inside the renderer's transaction the role is travel_public, and after it the request's
    role is back."""
    from django.db import connection

    from tests.helpers import current_role
    from travel.public.views import public_reads

    before = current_role()
    with public_reads():
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_user")
            assert cursor.fetchone()[0] == "travel_public"
    assert current_role() == before


# --- The interactive map (item 39, D-440) --------------------------------------------------------


def _fake_build(tmp_path, settings):
    """A built SPA's Vite manifest: the map entry imports a shared chunk carrying the CSS."""
    vite = tmp_path / "app" / ".vite"
    vite.mkdir(parents=True)
    (vite / "manifest.json").write_text(
        json.dumps(
            {
                "src/public/map.ts": {
                    "file": "assets/publicmap-abc123.js",
                    "isEntry": True,
                    "imports": ["_shared-x.js"],
                },
                "_shared-x.js": {"file": "assets/shared-x.js", "css": ["assets/shared-x.css"]},
                "index.html": {"file": "assets/index-y.js", "css": ["assets/index-y.css"]},
            }
        )
    )
    settings.SPA_ROOT = tmp_path


def test_with_a_build_the_map_script_comes_only_from_this_origin(
    client, published, settings, tmp_path
):
    _fake_build(tmp_path, settings)
    _alice, trip = published
    response = page(client, trip)
    body = response.content.decode()
    assert '<script type="module" src="/app/assets/publicmap-abc123.js"></script>' in body
    assert '<link rel="stylesheet" href="/app/assets/shared-x.css">' in body
    assert "index-y" not in body  # only the map entry's own chunks
    assert body.count("<script") == 1  # no inline script
    assert f'data-src="/t/{trip.public_slug}/map"' in body
    assert "<svg" in body  # still there for visitors without script
    csp = dict(
        part.strip().split(" ", 1) for part in response["Content-Security-Policy"].split(";")
    )
    assert csp["default-src"] == "'none'"
    assert csp["script-src"] == "'self'"
    assert "unsafe" not in response["Content-Security-Policy"]
    assert csp["connect-src"] == f"'self' {settings.BASEMAP_ORIGIN}"
    assert csp["frame-ancestors"] == "'none'" and csp["base-uri"] == "'none'"
    assert response["X-Robots-Tag"] == "noindex, nofollow"


def _csp(response) -> dict:
    return dict(
        part.strip().split(" ", 1) for part in response["Content-Security-Policy"].split(";")
    )


def test_a_page_embeds_the_self_hosted_basemap_only_with_the_public_switch(
    client, published, settings, tmp_path
):
    """D-480: visitors' maps use the app's own basemap only when TRAVEL_BASEMAP_PUBLIC is on
    too; with the fallback "none" the page no longer allows the hosted basemap's host."""
    from tests.test_basemap import archive_bytes, install_assets

    _fake_build(tmp_path / "spa", settings)
    root = tmp_path / "basemap"
    root.mkdir()
    (root / "region.pmtiles").write_bytes(archive_bytes())
    install_assets(root)
    settings.BASEMAP_DIR = root
    settings.BASEMAP_SELF_HOSTED = True
    _alice, trip = published

    settings.BASEMAP_PUBLIC = False
    plain = page(client, trip)
    assert "data-basemap" not in plain.content.decode()
    assert _csp(plain)["connect-src"] == f"'self' {settings.BASEMAP_ORIGIN}"

    settings.BASEMAP_PUBLIC = True
    on = page(client, trip)
    body = on.content.decode()
    assert "data-basemap=" in body and "&quot;base&quot;: &quot;/pm/basemap&quot;" in body
    assert _csp(on)["connect-src"] == f"'self' {settings.BASEMAP_ORIGIN}"  # fallback "hosted"
    assert "unsafe" not in on["Content-Security-Policy"]

    settings.BASEMAP_FALLBACK = "none"
    sealed = page(client, trip)
    assert _csp(sealed)["connect-src"] == "'self'"
    assert _csp(sealed)["img-src"] == "'self' data: blob:"


def test_a_trip_without_lines_or_a_profile_page_runs_no_script(
    client, published, settings, tmp_path
):
    _fake_build(tmp_path, settings)
    alice, _trip = published
    with as_owner():
        PublicProfile.objects.create(user=alice, slug="synthetic-a", display_name="A", enabled=True)
        bare = TripFactory(owner=alice, visibility="public", public_mode="unlisted")
    builder.process_queue()
    for path in (f"/t/{bare.public_slug}", "/u/synthetic-a"):
        response = client.get(path)
        assert response.status_code == 200
        assert "<script" not in response.content.decode()
        assert "script-src" not in response["Content-Security-Policy"]


def test_without_a_build_a_debug_server_points_at_vite(client, published, settings, tmp_path):
    settings.SPA_ROOT = tmp_path  # nothing built
    settings.DEBUG = True
    _alice, trip = published
    response = page(client, trip, HTTP_HOST="localhost")
    dev_script = '<script type="module" src="/app/src/public/map.ts"></script>'
    assert dev_script in response.content.decode()
    settings.DEBUG = False
    assert "<script" not in page(client, trip).content.decode()


def test_the_map_data_is_the_snapshots_lines_and_their_mode_only(client, published):
    alice, trip = published
    with as_owner():
        client.force_login(alice)
    response = client.get(f"/t/{trip.public_slug}/map")
    assert response.status_code == 200
    assert response["Content-Type"] == "application/geo+json"
    assert response["X-Robots-Tag"] == "noindex, nofollow"
    assert response["Cache-Control"] == "no-store"
    assert not response.cookies
    data = response.json()
    assert data["type"] == "FeatureCollection"
    (feature,) = data["features"]
    assert feature["properties"] == {"mode": "drive"}
    assert feature["geometry"]["coordinates"] == [[-97.0, 37.7], [-96.0, 37.7]]
    assert set(data) == {"type", "features"}
    assert client.get("/t/" + "A" * 22 + "/map").status_code == 404
    with as_owner():
        Trip.objects.filter(pk=trip.pk).update(visibility="family", public_mode="")
    assert client.get(f"/t/{trip.public_slug}/map").status_code == 404


# --- Indexing (item 39, D-440) -------------------------------------------------------------------


def test_indexing_follows_the_profiles_opt_in(client, published):
    alice, trip = published
    with as_owner():
        PublicProfile.objects.create(user=alice, slug="synthetic-a", display_name="A", enabled=True)
        Trip.objects.filter(pk=trip.pk).update(public_mode="listed")
    builder.process_queue()
    listed = f"/u/synthetic-a/{trip.public_slug}"
    for path in ("/u/synthetic-a", listed, f"/t/{trip.public_slug}"):
        response = client.get(path)
        assert response["X-Robots-Tag"] == "noindex, nofollow", path
        assert '<meta name="robots" content="noindex, nofollow">' in response.content.decode()
    with as_owner():
        PublicProfile.objects.filter(user=alice).update(allow_indexing=True)
    for path in ("/u/synthetic-a", listed):
        response = client.get(path)
        assert response["X-Robots-Tag"] == "index, follow, noarchive", path
        meta = '<meta name="robots" content="index, follow, noarchive">'
        assert meta in response.content.decode()
    # The unlisted address, the map data and photos stay out of search engines.
    assert page(client, trip)["X-Robots-Tag"] == "noindex, nofollow"
    assert client.get(f"/t/{trip.public_slug}/map")["X-Robots-Tag"] == "noindex, nofollow"
    with as_owner():
        PublicProfile.objects.filter(user=alice).update(allow_indexing=False)
    assert client.get("/u/synthetic-a")["X-Robots-Tag"] == "noindex, nofollow"
