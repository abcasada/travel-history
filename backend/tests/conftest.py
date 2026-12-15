"""Every database test runs as the runtime role `travel_app`, so row-level security and table
privileges apply exactly as in production. The test database itself is created and migrated by
the owner role (pytest-django's setup); fixtures that need to bypass RLS to build data use
`tests.helpers.as_owner()` explicitly."""

import pytest
from django.db import connections

from tests.routing_fakes import fake  # noqa: F401 (fixture: fake routing providers)

RATELIMIT_ALIAS = "ratelimit"


@pytest.fixture(autouse=True)
def _forget_provider_failures():
    """A test that makes the identity provider unreachable mustn't make the next ones refuse
    bearer tokens (travel.accounts.oidc backs off for PROVIDER_RETRY_SECONDS), nor one that
    makes Valhalla unreachable skip it in the next ones (VALHALLA_RETRY_SECONDS)."""
    from travel.accounts import oidc
    from travel.routing import providers

    oidc.reset_provider_backoff()
    providers.reset_valhalla_backoff()
    yield
    oidc.reset_provider_backoff()
    providers.reset_valhalla_backoff()


def _uses_rate_limiter(marker) -> bool:
    databases = marker.kwargs.get("databases") or ()
    return databases == "__all__" or RATELIMIT_ALIAS in databases


@pytest.fixture(autouse=True)
def _run_db_tests_as_app_role(request):
    marker = request.node.get_closest_marker("django_db")
    if marker is None or request.node.get_closest_marker("as_owner"):
        yield
        return
    request.getfixturevalue("db" if not marker.kwargs.get("transaction") else "transactional_db")
    aliases = ["default", RATELIMIT_ALIAS] if _uses_rate_limiter(marker) else ["default"]
    for alias in aliases:
        with connections[alias].cursor() as cursor:
            cursor.execute("SET ROLE travel_app")
    yield
    for alias in aliases:
        with connections[alias].cursor() as cursor:
            cursor.execute("RESET ROLE")
    if RATELIMIT_ALIAS in aliases:
        # The limiter's connection autocommits (D-77): its rows outlive the test's rollback.
        with connections[RATELIMIT_ALIAS].cursor() as cursor:
            cursor.execute("DELETE FROM core_ratelimitbucket")


@pytest.fixture(autouse=True)
def _public_alias_reads_the_test_transaction(request):
    """The public renderer reads through the `public` alias, switching to `travel_public` with
    `SET LOCAL ROLE` (travel.public.views). In production that alias is its own connection;
    here it is the test's connection, so the renderer sees the test's uncommitted rows and the
    role switch is still real (the owner role, which opened the connection, may take it). Taken
    after the `db` fixture, which forbids aliases a test didn't ask for."""
    marker = request.node.get_closest_marker("django_db")
    if marker is None:
        yield
        return
    request.getfixturevalue("db" if not marker.kwargs.get("transaction") else "transactional_db")
    original = connections["public"]
    connections["public"] = connections["default"]
    yield
    connections["public"] = original
