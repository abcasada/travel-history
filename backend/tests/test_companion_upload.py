"""The companion's photo uploads with an upload token (work-order item 32b, D-290;
docs/companion-upload.md), end to end through the API.

- The documented flow works without a session or CSRF token, and records its origin.
- The token reaches the five upload endpoints and nothing else: every other route answers 401.
- Revoking a token stops it mid-upload and stops its uploads still on their way; a token for a
  removed participant adds nothing to that trip.
- Rate limits, body limits, and the token never reaching logs, error reports or the database.
"""

import hashlib
import logging
import re

import pytest
from django.db import connection
from django.test import Client
from django.utils import timezone
from django.views.debug import ExceptionReporter

from tests import photo_data
from tests.factories import ParticipantFactory, TripFactory, upload_token, user_with_person
from tests.helpers import as_owner, sample_paths
from tests.test_tracking_secrets import everything_logged
from travel.accounts.models import UploadToken
from travel.media import uploads
from travel.media.models import Media, PhotoUpload
from travel.trips.models import TripParticipant

pytestmark = pytest.mark.django_db(databases=["default", "ratelimit"])

API = "/api/v1"
CHUNK = 4096


@pytest.fixture(autouse=True)
def bulk(settings, tmp_path):
    settings.BULK_DIR = tmp_path
    settings.TRAVEL_UPLOAD_CHUNK_BYTES = CHUNK
    return tmp_path


@pytest.fixture
def family(db):
    """Alice owns a trip; Bob is on it; Carol isn't."""
    with as_owner():
        alice, bob, carol = (user_with_person(display_name=n) for n in ("Alice", "Bob", "Carol"))
        trip = TripFactory(owner=alice, visibility="family")
        ParticipantFactory(trip=trip, person=bob.person, added_by=alice)
    return alice, bob, carol, trip


def companion(secret: str) -> Client:
    """The companion app: no cookies, so no session and no CSRF token; Django's checks on."""
    return Client(enforce_csrf_checks=True, headers={"Authorization": f"Bearer {secret}"})


def browser(user) -> Client:
    client = Client()
    with as_owner():
        client.force_login(user)
    return client


def start(client, trip_id, size):
    return client.post(
        f"{API}/trips/{trip_id}/photos/uploads", {"size": size}, content_type="application/json"
    )


def send(client, upload_id, index, chunk):
    return client.put(
        f"{API}/photos/uploads/{upload_id}/chunks/{index}",
        chunk,
        content_type="application/octet-stream",
        headers={"X-Chunk-SHA256": hashlib.sha256(chunk).hexdigest()},
    )


def send_all(client, upload_id, data: bytes, first=0):
    for index, offset in enumerate(range(0, len(data), CHUNK)):
        if index >= first:
            response = send(client, upload_id, index, data[offset : offset + CHUNK])
            assert response.status_code == 200, response.content


def status(user, upload_id) -> PhotoUpload:
    with as_owner():
        return PhotoUpload.objects.get(pk=upload_id)


# --- The flow ----------------------------------------------------------------------------------


def test_the_documented_flow_works_without_a_session(family):
    alice, _bob, _carol, trip = family
    token, secret = upload_token(alice)
    phone = companion(secret)
    data = photo_data.jpeg(size=(1200, 900))
    created = start(phone, trip.pk, len(data))
    assert created.status_code == 201, created.content
    info = created.json()
    assert info["chunk_size"] == CHUNK and info["next_index"] == 0 and info["status"] == "open"
    send_all(phone, info["id"], data)
    done = phone.post(f"{API}/photos/uploads/{info['id']}/complete")
    assert done.status_code == 202 and done.json()["status"] == "processing"
    uploads.process_photo(info["id"], alice.pk)
    result = phone.get(f"{API}/photos/uploads/{info['id']}").json()
    assert result["status"] == "done" and result["media_id"] is not None
    row = status(alice, info["id"])
    assert (row.origin, row.upload_token_id) == ("upload_token", token.pk)
    with as_owner():
        assert Media.objects.get(pk=result["media_id"]).author_id == alice.pk
        assert UploadToken.objects.get(pk=token.pk).last_used_at is not None
    # The browser sees the companion's upload; the companion can't fetch the photo itself.
    assert browser(alice).get(f"{API}/photos/uploads/{info['id']}").status_code == 200
    assert phone.get(f"{API}/media/{result['media_id']}/display").status_code == 401


def test_a_retried_chunk_and_a_resume_at_next_index(family):
    alice, _bob, _carol, trip = family
    _token, secret = upload_token(alice)
    phone = companion(secret)
    data = b"x" * (CHUNK * 2 + 10)
    info = start(phone, trip.pk, len(data)).json()
    first = data[:CHUNK]
    assert send(phone, info["id"], 0, first).status_code == 200
    assert send(phone, info["id"], 0, first).status_code == 200  # a retried last chunk
    skipped = send(phone, info["id"], 2, data[2 * CHUNK :])
    assert skipped.status_code == 409
    resume_at = phone.get(f"{API}/photos/uploads/{info['id']}").json()["next_index"]
    assert resume_at == 1
    send_all(phone, info["id"], data, first=resume_at)
    assert phone.post(f"{API}/photos/uploads/{info['id']}/complete").status_code == 202


def test_browser_uploads_record_their_origin(family):
    alice, _bob, _carol, trip = family
    info = start(browser(alice), trip.pk, 10).json()
    row = status(alice, info["id"])
    assert (row.origin, row.upload_token_id) == ("session", None)


def test_a_browser_session_still_needs_its_csrf_token():
    """Bearer clients skip CSRF only because they send no session cookie."""
    with as_owner():
        user = user_with_person()
    client = Client(enforce_csrf_checks=True)
    with as_owner():
        client.force_login(user)
    response = client.post(f"{API}/upload-tokens", {"name": "x"}, content_type="application/json")
    assert response.status_code == 403


# --- What the token reaches --------------------------------------------------------------------

UPLOAD_ENDPOINTS = re.compile(
    r"/api/v1/(trips/[^/]+/photos/uploads|photos/uploads/[^/]+(/complete|/chunks/[^/]+)?"
    r"|companion/(session|trips))"  # its own pairing and the trip picker (D-390)
)


# The import uploads and the batches they make (D-430): 403 for a token without `imports`;
# tests/test_companion_imports.py covers them with it.
IMPORT_ENDPOINTS = re.compile(r"/api/v1/(uploads(/[^/]+(/complete|/chunks/[^/]+)?)?|imports/[^/]+)")


@pytest.mark.parametrize("imports", [False, True], ids=["photos", "with_imports"])
def test_the_token_opens_nothing_but_the_upload_endpoints(family, imports):
    alice, _bob, _carol, _trip = family
    scopes = ["photos", "trips_read"] + (["imports"] if imports else [])
    _token, secret = upload_token(alice, scopes=scopes)
    phone = companion(secret)
    paths = sorted(
        {
            path
            for path in sample_paths()
            # Not the API's root (nothing there) nor the trackers' endpoints (their own tokens).
            if path.startswith("/api/v1/")
            and path != "/api/v1/"
            and not path.startswith("/api/v1/ingest/")
        }
    )
    assert len(paths) > 80
    checked = 0
    for path in paths:
        if UPLOAD_ENDPOINTS.fullmatch(path):
            continue
        import_endpoint = IMPORT_ENDPOINTS.fullmatch(path) is not None
        if import_endpoint and imports:
            continue
        for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            response = phone.generic(method, path, "{}", content_type="application/json")
            if import_endpoint and response.status_code == 403:
                assert b"no imports scope" in response.content, (method, path)
                continue
            # 405: no such method on that path (decided before anyone is asked who they are);
            # 403 only from Django's CSRF check on the non-API docs view.
            refused = response.status_code in (401, 405) or (
                response.status_code == 403 and b"CSRF" in response.content
            )
            assert refused, (method, path, response.status_code, response.content)
            checked += response.status_code == 401
    assert checked > 100


def test_trips_the_token_cant_add_photos_to_dont_exist_for_it(family):
    alice, bob, carol, trip = family
    with as_owner():
        private = TripFactory(owner=alice, visibility="private")
        ParticipantFactory(trip=private, person=bob.person, added_by=alice)
    _t, bobs = upload_token(bob)
    _t, carols = upload_token(carol)
    assert start(companion(bobs), trip.pk, 10).status_code == 201
    assert start(companion(bobs), private.pk, 10).status_code == 404
    assert start(companion(carols), trip.pk, 10).status_code == 404  # sees it, adds nothing
    assert start(browser(carol), trip.pk, 10).status_code == 403  # her browser may know that
    assert start(companion(bobs), 999999, 10).status_code == 404


def test_a_token_sees_only_its_own_uploads(family):
    alice, bob, _carol, trip = family
    _t, phone_secret = upload_token(alice, "phone")
    _t, tablet_secret = upload_token(alice, "tablet")
    _t, bobs = upload_token(bob)
    from_phone = start(companion(phone_secret), trip.pk, 10).json()["id"]
    from_browser = start(browser(alice), trip.pk, 10).json()["id"]
    for secret, upload_id in (
        (tablet_secret, from_phone),
        (bobs, from_phone),
        (phone_secret, from_browser),
    ):
        client = companion(secret)
        assert client.get(f"{API}/photos/uploads/{upload_id}").status_code == 404
        assert send(client, upload_id, 0, b"x" * 10).status_code == 404
        assert client.post(f"{API}/photos/uploads/{upload_id}/complete").status_code == 404
        assert client.delete(f"{API}/photos/uploads/{upload_id}").status_code == 404


@pytest.mark.parametrize(
    "header",
    [
        "Bearer upl_short",
        "Bearer upl_" + "A" * 43,  # well formed, unknown
        "Bearer trk_" + "A" * 43,  # a tracker's token
        "Basic dXBsOnBhc3M=",
    ],
)
def test_refused_tokens_get_401(family, header):
    trip = family[3]
    client = Client(enforce_csrf_checks=True, headers={"Authorization": header})
    response = start(client, trip.pk, 10)
    assert response.status_code == 401, response.content


def test_a_deactivated_or_demoted_accounts_token_is_refused(family):
    alice, bob, _carol, trip = family
    _t, alices = upload_token(alice)
    _t, bobs = upload_token(bob)
    with as_owner():
        type(alice).objects.filter(pk=alice.pk).update(is_active=False)
        type(bob).objects.filter(pk=bob.pk).update(role="viewer")
    assert start(companion(alices), trip.pk, 10).status_code == 401
    assert start(companion(bobs), trip.pk, 10).status_code == 401


# --- Revocation and removal --------------------------------------------------------------------


def test_revoking_stops_the_token_mid_upload(family, bulk):
    alice, _bob, _carol, trip = family
    token, secret = upload_token(alice)
    phone = companion(secret)
    data = b"y" * (CHUNK + 10)
    info = start(phone, trip.pk, len(data)).json()
    assert send(phone, info["id"], 0, data[:CHUNK]).status_code == 200
    part = uploads.part_path(status(alice, info["id"]))
    assert part.is_file()

    revoked = browser(alice).post(f"{API}/upload-tokens/{token.pk}/revoke")
    assert revoked.status_code == 200 and revoked.json()["revoked_at"] is not None
    assert send(phone, info["id"], 1, data[CHUNK:]).status_code == 401
    assert phone.get(f"{API}/photos/uploads/{info['id']}").status_code == 401
    assert start(phone, trip.pk, 10).status_code == 401
    assert status(alice, info["id"]).status == "aborted"
    assert not part.exists()


def test_revoking_fails_an_upload_waiting_for_the_worker(family):
    alice, _bob, _carol, trip = family
    token, secret = upload_token(alice)
    phone = companion(secret)
    data = photo_data.jpeg(size=(400, 300))
    info = start(phone, trip.pk, len(data)).json()
    send_all(phone, info["id"], data)
    assert phone.post(f"{API}/photos/uploads/{info['id']}/complete").status_code == 202
    assert browser(alice).post(f"{API}/upload-tokens/{token.pk}/revoke").status_code == 200
    uploads.process_photo(info["id"], alice.pk)  # the queued job finds nothing to do
    row = status(alice, info["id"])
    assert (row.status, row.error, row.media_id) == ("failed", uploads.REVOKED, None)
    with as_owner():
        assert not Media.objects.filter(trip=trip).exists()


def test_a_revocation_while_the_worker_has_the_photo_keeps_it_out(family, bulk):
    """Revoked between the worker's start and its last write (no API call to stop it): row-level
    security refuses to finish the upload, so the photo isn't recorded and its files go."""
    alice, _bob, _carol, trip = family
    token, secret = upload_token(alice)
    phone = companion(secret)
    data = photo_data.jpeg(size=(400, 300))
    info = start(phone, trip.pk, len(data)).json()
    send_all(phone, info["id"], data)
    phone.post(f"{API}/photos/uploads/{info['id']}/complete")
    with as_owner():
        UploadToken.objects.filter(pk=token.pk).update(revoked_at=timezone.now())
    uploads.process_photo(info["id"], alice.pk)
    row = status(alice, info["id"])
    assert (row.status, row.error) == ("failed", uploads.REVOKED)
    with as_owner():
        assert not Media.objects.filter(trip=trip).exists()
    assert not [p for p in (bulk / "media").rglob("*") if p.is_file()]


def test_a_removed_participants_token_adds_nothing_to_that_trip(family):
    _alice, bob, _carol, trip = family
    _t, secret = upload_token(bob)
    phone = companion(secret)
    data = photo_data.jpeg(size=(400, 300))
    info = start(phone, trip.pk, len(data)).json()
    send_all(phone, info["id"], data)
    phone.post(f"{API}/photos/uploads/{info['id']}/complete")
    with as_owner():
        TripParticipant.objects.filter(trip=trip, person=bob.person).delete()
    uploads.process_photo(info["id"], bob.pk)
    row = status(bob, info["id"])
    assert (row.status, row.error) == ("failed", uploads.NO_LONGER)
    assert start(phone, trip.pk, 10).status_code == 404
    with as_owner():
        assert not Media.objects.filter(trip=trip).exists()


# --- Limits ------------------------------------------------------------------------------------


def test_per_token_rate_limit(family, settings):
    alice, _bob, _carol, trip = family
    settings.UPLOAD_TOKEN_RATE_PER_TOKEN = 3
    _t, secret = upload_token(alice)
    _t, other = upload_token(alice, "tablet")
    phone = companion(secret)
    info = start(phone, trip.pk, 10).json()
    for _ in range(2):
        assert phone.get(f"{API}/photos/uploads/{info['id']}").status_code == 200
    limited = phone.get(f"{API}/photos/uploads/{info['id']}")
    assert limited.status_code == 429
    assert int(limited["Retry-After"]) >= 1
    assert start(companion(other), trip.pk, 10).status_code == 201  # its own bucket


def test_per_address_rate_limit_comes_before_the_lookup(family, settings):
    trip = family[3]
    settings.UPLOAD_TOKEN_RATE_PER_IP = 2
    bad = companion("upl_" + "B" * 43)
    assert start(bad, trip.pk, 10).status_code == 401
    assert start(bad, trip.pk, 10).status_code == 401
    assert start(bad, trip.pk, 10).status_code == 429
    assert start(companion("upl_short"), trip.pk, 10).status_code == 429


def test_a_chunk_above_the_limit_is_refused_before_anything_reads_it(family):
    alice, _bob, _carol, trip = family
    _t, secret = upload_token(alice)
    phone = companion(secret)
    info = start(phone, trip.pk, 10).json()
    response = phone.generic(
        "PUT",
        f"{API}/photos/uploads/{info['id']}/chunks/0",
        b"z" * (CHUNK + 1),
        content_type="application/octet-stream",
        headers={"X-Chunk-SHA256": "0" * 64},
    )
    assert response.status_code == 413


# --- Secrets -----------------------------------------------------------------------------------


def test_no_request_path_logs_the_token(family, settings, caplog, monkeypatch):
    alice, _bob, _carol, trip = family
    token, secret = upload_token(alice)
    _r, revoked_secret = upload_token(alice, "old", revoked=True)
    settings.UPLOAD_TOKEN_RATE_PER_TOKEN = 5
    caplog.set_level(logging.DEBUG)
    phone = Client(raise_request_exception=False, headers={"Authorization": f"Bearer {secret}"})
    info = start(phone, trip.pk, 10).json()
    responses = [
        phone.get(f"{API}/photos/uploads/{info['id']}"),
        send(phone, info["id"], 3, b"x"),  # 409
        start(companion(revoked_secret), trip.pk, 10),  # 401
        phone.get(f"{API}/me"),  # 401: not an upload endpoint
    ]

    def explode(*_args, **_kwargs):
        raise RuntimeError("storage failed")

    monkeypatch.setattr(uploads, "receive_chunk", explode)
    responses.append(send(phone, info["id"], 0, b"x" * 10))  # 500
    responses += [phone.get(f"{API}/photos/uploads/{info['id']}") for _ in range(3)]  # to 429
    assert [r.status_code for r in responses] == [200, 409, 401, 401, 500, 200, 429, 429]
    for response in responses:
        assert secret not in response.content.decode()

    logged = everything_logged(caplog.records)
    assert "storage failed" in logged
    for value in (secret, secret[4:], revoked_secret, token.token_hash):
        assert value not in logged
    (error,) = [r for r in caplog.records if r.levelno >= logging.ERROR and r.exc_info]
    report = ExceptionReporter(error.request, *error.exc_info).get_traceback_text()
    assert "storage failed" in report and secret not in report


def test_the_token_is_stored_nowhere_in_the_database(family):
    alice, _bob, _carol, trip = family
    created = browser(alice).post(
        f"{API}/upload-tokens", {"name": "Synthetic phone"}, content_type="application/json"
    )
    secret = created.json()["token"]
    assert start(companion(secret), trip.pk, 10).status_code == 201
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
            "AND tablename <> 'spatial_ref_sys'"
        )
        found = []
        for (table,) in cursor.fetchall():
            quoted = connection.ops.quote_name(table)
            # Table names come from the catalog, never from input.
            sql = f"SELECT count(*) FROM {quoted} t WHERE t::text LIKE %s"  # noqa: S608
            cursor.execute(sql, [f"%{secret[4:]}%"])
            if cursor.fetchone()[0]:
                found.append(table)
        cursor.execute("SELECT token_hash, token_prefix FROM accounts_uploadtoken")
        ((stored_hash, prefix),) = cursor.fetchall()
    assert found == []
    assert stored_hash == hashlib.sha256(secret.encode()).hexdigest()
    assert secret.startswith(prefix) and len(prefix) == 8
