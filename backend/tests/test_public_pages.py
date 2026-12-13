"""The public renderer (permissions.md §6.5; item 38, D-420): when pages answer at all (D-96,
D-105: only once the scope is `all`, never on a DEBUG server's public host names), the headers
they carry, no cookies, rate limits, and which address shows which page."""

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
