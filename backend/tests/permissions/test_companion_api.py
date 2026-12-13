"""The companion's own endpoints (work-order item 44b, D-390): `GET /companion/session` and the
trip picker `GET /companion/trips` (`trips_read` scope), for every actor of the synthetic family
and every token state (live, paired before the scope existed, revoked, another account's, none),
at the API and at the SQL level as `travel_app` through the view `trips_companiontrip`
(trips migration 0016). permissions.md §6.3 rows "Companion: …".
"""

import datetime as dt

import pytest
from django.db import connection
from django.test import Client
from django.utils import timezone

from tests.factories import ParticipantFactory, TripFactory, upload_token
from tests.helpers import as_owner
from tests.permissions.test_matrix import _rolled_back, updates
from tests.permissions.test_trips_api import ACTORS, API, as_actor, call
from travel.accounts.models import UploadToken, User
from travel.core import policy
from travel.core.rls import set_context
from travel.trips import companion

pytestmark = pytest.mark.django_db(databases=["default", "ratelimit"])

PICKER_FIELDS = {"id", "title", "start_date", "end_date"}
PHOTOS_ONLY = ["photos"]  # a token paired before D-390


def phone(secret: str) -> Client:
    return Client(enforce_csrf_checks=True, headers={"Authorization": f"Bearer {secret}"})


def _names(f) -> dict[int, str]:
    return {trip.pk: vis for vis, trip in f.trips.items()} | {
        f.admin_private_trip.pk: "admin_private"
    }


# Confirmed trips each account may add photos to (owner or participant; Admins and Members).
MAY_ADD = {
    "admin": {"admin_private"},
    "alice": {"private", "participants", "family", "public"},
    "bob": {"participants", "family", "public"},  # a participant on each, sees private too
    "carol": set(),  # sees the family trip, adds nothing to it
    "victor": None,  # a Viewer: the token itself is refused
    "ivan": None,  # deactivated: refused
    "anon": None,
}


# --- API, per actor (a new token: photos and trips_read) ------------------------------------


@pytest.mark.parametrize("actor_name", ACTORS)
def test_picker_and_session_per_actor(family, actor_name):
    f = family
    expected = MAY_ADD[actor_name]
    if actor_name == "anon":
        client = Client()  # no token, no session
    else:
        _token, secret = upload_token(getattr(f, actor_name))
        client = phone(secret)
    trips = client.get(f"{API}/companion/trips")
    session = client.get(f"{API}/companion/session")
    if expected is None:
        assert trips.status_code == session.status_code == 401
        return
    assert trips.status_code == 200, trips.content
    rows = trips.json()
    assert {_names(f)[row["id"]] for row in rows} == expected
    assert all(set(row) == PICKER_FIELDS for row in rows)
    assert session.status_code == 200
    assert session.json()["scopes"] == ["photos", "trips_read"]


# --- API, per token state ----------------------------------------------------------------------


def test_a_token_paired_before_the_scope_gets_403_for_the_list_but_its_session(family):
    f = family
    _token, secret = upload_token(f.alice, scopes=PHOTOS_ONLY)
    client = phone(secret)
    assert client.get(f"{API}/companion/trips").status_code == 403
    session = client.get(f"{API}/companion/session")
    assert session.status_code == 200
    assert session.json()["scopes"] == ["photos"]
    # Photos still go up with it.
    started = client.post(
        f"{API}/trips/{f.trips['family'].pk}/photos/uploads",
        {"size": 10},
        content_type="application/json",
    )
    assert started.status_code == 201


def test_a_revoked_token_gets_401_on_both(family):
    f = family
    _token, secret = upload_token(f.alice, revoked=True)
    client = phone(secret)
    assert client.get(f"{API}/companion/trips").status_code == 401
    assert client.get(f"{API}/companion/session").status_code == 401


def test_a_token_revoked_on_the_devices_page_stops_at_once(family, client):
    f = family
    token, secret = upload_token(f.alice)
    assert phone(secret).get(f"{API}/companion/trips").status_code == 200
    as_actor(client, f, "alice")
    assert call(client, "POST", f"{API}/upload-tokens/{token.pk}/revoke").status_code == 200
    assert phone(secret).get(f"{API}/companion/trips").status_code == 401
    assert phone(secret).get(f"{API}/companion/session").status_code == 401


def test_another_accounts_token_lists_that_accounts_trips_only(family):
    f = family
    _token, bobs = upload_token(f.bob)
    listed = {row["id"] for row in phone(bobs).get(f"{API}/companion/trips").json()}
    assert f.trips["private"].pk not in listed
    assert f.admin_private_trip.pk not in listed


@pytest.mark.parametrize("actor_name", ["admin", "alice", "bob", "victor"])
def test_a_browser_session_or_unknown_token_gets_401(family, client, actor_name):
    as_actor(client, family, actor_name)
    for path in ("trips", "session"):
        assert call(client, "GET", f"{API}/companion/{path}").status_code == 401
    bogus = phone("upl_" + "A" * 43)
    assert bogus.get(f"{API}/companion/trips").status_code == 401
    assert bogus.get(f"{API}/companion/session").status_code == 401


def test_the_session_names_the_token_and_the_photo_limits(family, settings):
    settings.TRAVEL_PHOTO_MAX_BYTES = 1234
    token, secret = upload_token(family.bob, "Bob's phone")
    body = phone(secret).get(f"{API}/companion/session").json()
    assert body["token_prefix"] == token.token_prefix == secret[:8]
    assert body["name"] == "Bob's phone"
    assert body["photo_limits"]["max_bytes"] == 1234
    assert body["photo_limits"]["chunk_bytes"] == settings.TRAVEL_UPLOAD_CHUNK_BYTES
    assert "jpeg" in body["photo_limits"]["formats"]
    assert secret not in str(body)


def test_new_tokens_get_trips_read_and_show_it_on_the_devices_page(family, client):
    as_actor(client, family, "carol")
    created = call(client, "POST", f"{API}/upload-tokens", {"name": "P"}).json()
    assert created["device"]["scopes"] == ["photos", "trips_read"]
    listed = call(client, "GET", f"{API}/upload-tokens").json()
    assert listed[0]["scopes"] == ["photos", "trips_read"]


# --- SQL, as travel_app --------------------------------------------------------------------------


def _view_ids() -> set[int]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT id FROM trips_companiontrip")
        return {row[0] for row in cursor.fetchall()}


@pytest.mark.parametrize("actor_name", ["admin", "alice", "bob", "carol", "victor", "ivan"])
def test_the_view_shows_a_scoped_tokens_trips_and_nothing_to_anyone_else(family, actor_name):
    f = family
    actor: User = getattr(f, actor_name)
    token, _ = upload_token(actor)
    old, _ = upload_token(actor, "old", scopes=PHOTOS_ONLY)
    revoked, _ = upload_token(actor, "revoked", revoked=True)
    expected = MAY_ADD[actor_name] or set()
    set_context(actor.pk, upload_token=token.pk)
    assert {_names(f)[pk] for pk in _view_ids()} == expected
    assert policy.can_list_trips_with_token(actor, token) is (MAY_ADD[actor_name] is not None)
    for other in (old, revoked):
        set_context(actor.pk, upload_token=other.pk)
        assert _view_ids() == set()
    # The account itself, in the browser's context: the web app has its own trip list.
    set_context(actor.pk)
    assert _view_ids() == set()


def test_the_view_shows_nothing_for_someone_elses_token(family):
    f = family
    alices, _ = upload_token(f.alice)
    set_context(f.bob.pk, upload_token=alices.pk)  # not Bob's token
    assert _view_ids() == set()


def test_the_view_has_only_the_picker_columns(family):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'trips_companiontrip'"
        )
        assert {row[0] for row in cursor.fetchall()} == PICKER_FIELDS
        cursor.execute("SELECT reloptions FROM pg_class WHERE relname = 'trips_companiontrip'")
        assert "security_barrier=true" in cursor.fetchone()[0]


def test_the_scopes_are_fixed_and_known(family):
    f = family
    token, _ = upload_token(f.alice, scopes=PHOTOS_ONLY)
    set_context(f.alice.pk)
    assert not updates(UploadToken, token.pk, scopes=["photos", "trips_read"])
    with as_owner():
        # `imports` is known since accounts 0010 (D-430); `admin` never is.
        for bad in (["trips_read"], ["imports"], ["photos", "admin"], []):
            assert not _rolled_back(
                lambda bad=bad: UploadToken.objects.create(
                    user=f.alice, name="x", token_prefix="upl_x", token_hash="c" * 64, scopes=bad
                )
            )
        assert _rolled_back(
            lambda: UploadToken.objects.create(
                user=f.alice,
                name="x",
                token_prefix="upl_x",
                token_hash="c" * 64,
                scopes=["photos", "trips_read", "imports"],
            )
        )


# --- Which trips, in what order ----------------------------------------------------------------


def _trip(owner, start, end, **kw):
    with as_owner():
        return TripFactory(owner=owner, start_date=start, end_date=end, **kw)


def test_candidates_are_left_out_and_the_order_is_nearest_first(family):
    f = family
    today = timezone.now().date()
    day = dt.timedelta(days=1)
    far_past = _trip(f.alice, today - 900 * day, today - 890 * day)
    last_week = _trip(f.alice, today - 9 * day, today - 7 * day)
    next_year = _trip(f.alice, today + 300 * day, today + 310 * day)
    now = _trip(f.alice, today - 2 * day, today + 2 * day)
    tomorrow = _trip(f.alice, today + day, today + 3 * day)  # counts as in progress somewhere
    candidate = _trip(f.alice, today - 3 * day, today, status="candidate")
    with as_owner():
        bobs = TripFactory(owner=f.bob, start_date=today - 20 * day, end_date=today - 19 * day)
        ParticipantFactory(trip=bobs, person=f.alice.person, added_by=f.bob)
    _token, secret = upload_token(f.alice)
    rows = phone(secret).get(f"{API}/companion/trips").json()
    ids = [row["id"] for row in rows]
    assert candidate.pk not in ids
    order = [now, tomorrow, last_week, bobs, next_year, far_past]
    assert [pk for pk in ids if pk in {t.pk for t in order}] == [t.pk for t in order]


def test_the_list_is_capped(family):
    f = family
    today = timezone.now().date()
    with as_owner():
        for n in range(companion.LIMIT + 5):
            TripFactory(
                owner=f.carol,
                start_date=today - dt.timedelta(days=10 * n + 1),
                end_date=today - dt.timedelta(days=10 * n),
            )
    _token, secret = upload_token(f.carol)
    assert len(phone(secret).get(f"{API}/companion/trips").json()) == companion.LIMIT


def test_a_trip_transferred_away_drops_out_of_the_list(family):
    """D-360: the old owner keeps adding photos only if their person went on the trip."""
    f = family
    trip = f.trips["family"]
    _t, alices = upload_token(f.alice)
    _t, bobs = upload_token(f.bob)
    _t, carols = upload_token(f.carol)
    assert trip.pk in {r["id"] for r in phone(alices).get(f"{API}/companion/trips").json()}
    alice, carol = Client(), Client()
    with as_owner():
        alice.force_login(f.alice)
        carol.force_login(f.carol)
    offered = call(alice, "POST", f"{API}/transfers", {"to_user": f.carol.pk, "trips": [trip.pk]})
    assert offered.status_code == 200, offered.content
    offer_id = offered.json()["offers"][0]["id"]
    accepted = call(carol, "POST", f"{API}/transfers/accept", {"ids": [offer_id]})
    assert accepted.status_code == 200, accepted.content
    listed = {r["id"] for r in phone(alices).get(f"{API}/companion/trips").json()}
    assert trip.pk not in listed
    assert trip.pk in {r["id"] for r in phone(bobs).get(f"{API}/companion/trips").json()}
    assert trip.pk in {r["id"] for r in phone(carols).get(f"{API}/companion/trips").json()}
