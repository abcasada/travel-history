"""API answers aren't stored by any cache (41a F-13, delta review M-8, D-410): every `/api/`
response carries `Cache-Control: private, no-store` unless the endpoint set its own (photo files
`private, max-age=3600`, history tiles `private, max-age=300`). Some answers carry secrets: a new
upload token and its pairing link, an invite's link."""

import pytest

from tests.permissions.test_trips_api import API, as_actor, call

pytestmark = pytest.mark.django_db(databases=["default", "ratelimit"])

NO_STORE = "private, no-store"


def test_a_new_upload_token_is_not_stored(scenario, client):
    bob = as_actor(client, scenario, "bob")
    response = call(bob, "POST", f"{API}/upload-tokens", {"name": "P"})
    assert response.status_code == 201
    assert response["Cache-Control"] == NO_STORE


@pytest.mark.parametrize("actor", ["alice", "anon"])
def test_every_api_answer_is_not_stored(scenario, client, actor):
    as_actor(client, scenario, actor)
    for path in (f"{API}/trips", f"{API}/me", f"{API}/no-such-endpoint"):
        response = client.get(path)
        assert response["Cache-Control"] == NO_STORE, path


def test_pages_outside_the_api_are_left_alone(client):
    response = client.get("/healthz")
    assert response.get("Cache-Control") != NO_STORE
