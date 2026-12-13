"""Timeline uploads from the companion with an upload token's `imports` scope (work-order item
44c, D-430; docs/companion-upload.md), end to end through the API.

- Opt-in at pairing; the session endpoint tells the app what it may send.
- A token with the scope uploads a SYNTHETIC Timeline export exactly as the browser does: the same
  parser, dedupe and summary, recorded with its origin. It reads back only its own uploads and
  the batches they made, never the raw file, other batches, points or segments.
- A token without the scope gets 403; a revoked one 401; another account's token finds nothing.
- Revoking stops the token's open uploads and its batches not yet started.
"""

import hashlib

import pytest
from django.test import Client

from tests.factories import upload_token, user_with_person
from tests.helpers import as_owner
from tests.synth import timeline as synth
from travel.accounts.models import Role, UploadToken, User
from travel.history import uploads
from travel.history.models import (
    ImportBatch,
    LocationPoint,
    RawFile,
    TimelineSegment,
    UploadSession,
)

pytestmark = pytest.mark.django_db(databases=["default", "ratelimit"])

API = "/api/v1"
CHUNK = 4096
WITH_IMPORTS = ["photos", "trips_read", "imports"]


@pytest.fixture(autouse=True)
def bulk(settings, tmp_path):
    settings.BULK_DIR = tmp_path
    settings.TRAVEL_UPLOAD_CHUNK_BYTES = CHUNK
    settings.TRAVEL_UPLOAD_MAX_BYTES = 1_000_000
    settings.TRAVEL_USER_QUOTA_BYTES = 2_000_000
    return tmp_path


@pytest.fixture
def people(db):
    with as_owner():
        return user_with_person(display_name="Alice"), user_with_person(display_name="Bob")


def companion(secret: str) -> Client:
    """No cookies, so no session and no CSRF token; Django's checks on."""
    return Client(enforce_csrf_checks=True, headers={"Authorization": f"Bearer {secret}"})


def browser(user: User) -> Client:
    client = Client()
    with as_owner():
        client.force_login(user)
    return client


def timeline() -> bytes:
    return synth.dumps(synth.road_trip())


def start(client, data: bytes, kind="google_timeline", name="Timeline.json"):
    return client.post(
        f"{API}/uploads",
        {"filename": name, "size": len(data), "kind": kind, "content_type": "application/json"},
        content_type="application/json",
    )


def send_all(client, upload_id, data: bytes):
    for index, offset in enumerate(range(0, len(data), CHUNK)):
        chunk = data[offset : offset + CHUNK]
        response = client.put(
            f"{API}/uploads/{upload_id}/chunks/{index}",
            chunk,
            content_type="application/octet-stream",
            headers={"X-Chunk-SHA256": hashlib.sha256(chunk).hexdigest()},
        )
        assert response.status_code == 200, response.content


def upload(client, data: bytes) -> dict:
    """Start, send and complete; returns the batch the completion answered with."""
    created = start(client, data)
    assert created.status_code == 201, created.content
    send_all(client, created.json()["id"], data)
    done = client.post(f"{API}/uploads/{created.json()['id']}/complete")
    assert done.status_code == 202, done.content
    return {"upload": created.json(), "batch": done.json()}


def run_worker(user: User, upload_id: str) -> ImportBatch:
    return uploads.process_upload(upload_id, user.pk)


def history_of(user: User):
    with as_owner():
        segments = sorted(
            TimelineSegment.objects.filter(owner=user, is_current=True).values_list(
                "kind", "start_utc", "end_utc"
            )
        )
        points = sorted(LocationPoint.objects.filter(owner=user).values_list("ts", "source"))
    return segments, points


# --- Pairing ------------------------------------------------------------------------------------


def test_imports_is_opt_in_at_pairing(people):
    alice, _bob = people
    client = browser(alice)
    plain = client.post(f"{API}/upload-tokens", {"name": "P"}, content_type="application/json")
    assert plain.json()["device"]["scopes"] == ["photos", "trips_read"]
    asked = client.post(
        f"{API}/upload-tokens", {"name": "P", "imports": True}, content_type="application/json"
    )
    assert asked.json()["device"]["scopes"] == WITH_IMPORTS
    session = companion(asked.json()["token"]).get(f"{API}/companion/session").json()
    assert session["scopes"] == WITH_IMPORTS
    assert session["import_limits"] == {
        "max_bytes": 1_000_000,
        "chunk_bytes": CHUNK,
        "kinds": ["google_timeline", "gpx"],
    }
    without = companion(plain.json()["token"]).get(f"{API}/companion/session").json()
    assert without["import_limits"] is None


def test_a_viewer_gets_no_token_at_all(people):
    alice, _bob = people
    with as_owner():
        User.objects.filter(pk=alice.pk).update(role=Role.VIEWER)
    response = browser(alice).post(
        f"{API}/upload-tokens", {"name": "P", "imports": True}, content_type="application/json"
    )
    assert response.status_code == 403


# --- The flow -----------------------------------------------------------------------------------


def test_a_token_import_is_the_same_as_a_browser_import(people):
    """Same file, one account through the phone, one through the browser: the same batch, the
    same history; only the recorded origin differs."""
    alice, bob = people
    token, secret = upload_token(alice, scopes=WITH_IMPORTS)
    phone = companion(secret)
    data = timeline()
    assert data.startswith(b'{"SYNTHETIC"')

    sent = upload(phone, data)
    assert sent["batch"]["status"] == "queued"
    assert sent["upload"]["chunk_size"] == CHUNK
    run_worker(alice, sent["upload"]["id"])
    by_phone = phone.get(f"{API}/imports/{sent['batch']['id']}")
    assert by_phone.status_code == 200, by_phone.content

    web = browser(bob)
    sent_web = upload(web, data)
    run_worker(bob, sent_web["upload"]["id"])
    by_web = web.get(f"{API}/imports/{sent_web['batch']['id']}").json()

    phone_batch = by_phone.json()
    assert phone_batch["status"] == by_web["status"] == "done"

    def same(summary: dict) -> dict:
        return {key: value for key, value in summary.items() if key != "imported_at"}

    assert same(phone_batch["summary"]) == same(by_web["summary"])
    assert phone_batch["summary"]["segments"]["total"] > 0
    assert history_of(alice) == history_of(bob)
    assert history_of(alice)[0]
    # The token doesn't read the raw file: the phone named the file itself.
    assert phone_batch["original_name"] is None and phone_batch["size_bytes"] is None
    assert by_web["original_name"] == "Timeline.json"

    # Origin: the session, the batch and the archived raw file.
    with as_owner():
        session = UploadSession.objects.get(pk=sent["upload"]["id"])
        batch = ImportBatch.objects.get(pk=sent["batch"]["id"])
        assert (session.upload_token_id, session.uploaded_via) == (token.pk, "companion")
        assert batch.upload_token_id == token.pk
        assert RawFile.objects.get(pk=batch.raw_file_id).uploaded_via == "companion"
        web_batch = ImportBatch.objects.get(pk=sent_web["batch"]["id"])
        assert web_batch.upload_token_id is None
        assert RawFile.objects.get(pk=web_batch.raw_file_id).uploaded_via == "web"

    # The browser sees the phone's import among the account's own.
    listed = browser(alice).get(f"{API}/imports").json()
    assert [row["id"] for row in listed] == [sent["batch"]["id"]]
    assert listed[0]["original_name"] == "Timeline.json"


def test_identical_bytes_are_a_duplicate_as_from_the_browser(people):
    alice, _bob = people
    _token, secret = upload_token(alice, scopes=WITH_IMPORTS)
    data = timeline()
    first = upload(browser(alice), data)
    run_worker(alice, first["upload"]["id"])
    phone = companion(secret)
    again = upload(phone, data)
    run_worker(alice, again["upload"]["id"])
    result = phone.get(f"{API}/imports/{again['batch']['id']}").json()
    assert result["status"] == "duplicate"
    assert result["summary"] == {"duplicate_of_batch": first["batch"]["id"]}
    with as_owner():
        assert RawFile.objects.filter(owner=alice).count() == 1


def test_a_gpx_file_is_accepted_and_nothing_else(people):
    alice, _bob = people
    _token, secret = upload_token(alice, scopes=WITH_IMPORTS)
    phone = companion(secret)
    assert start(phone, b"<gpx/>", kind="gpx", name="ride.gpx").status_code == 201
    for kind in ("trip_sheet", "flighty", "flights_template", "myflightradar24"):
        refused = start(phone, b"x" * 10, kind=kind, name="f.csv")
        assert refused.status_code == 422, kind
    # The browser still uploads them.
    assert start(browser(alice), b"x" * 10, kind="flighty", name="f.csv").status_code == 201


def test_the_quota_counts_files_the_token_cant_read(people, settings):
    alice, _bob = people
    _token, secret = upload_token(alice, scopes=WITH_IMPORTS)
    data = timeline()
    first = upload(browser(alice), data)
    run_worker(alice, first["upload"]["id"])
    with as_owner():
        used = RawFile.objects.get(owner=alice).compressed_size
    settings.TRAVEL_USER_QUOTA_BYTES = used + 100
    phone = companion(secret)
    assert start(phone, b"x" * 101).status_code == 413
    assert start(phone, b"x" * 100).status_code == 201


# --- What it reads -------------------------------------------------------------------------------


def test_the_token_reads_only_its_own_uploads_and_batches(people):
    alice, _bob = people
    _token, secret = upload_token(alice, scopes=WITH_IMPORTS)
    _other, tablets = upload_token(alice, "tablet", scopes=WITH_IMPORTS)
    phone = companion(secret)
    web = upload(browser(alice), timeline())
    tablet = upload(companion(tablets), b'{"SYNTHETIC": 1}')
    mine = upload(phone, b'{"SYNTHETIC": 2}')
    assert phone.get(f"{API}/uploads/{mine['upload']['id']}").status_code == 200
    assert phone.get(f"{API}/imports/{mine['batch']['id']}").status_code == 200
    for other in (web, tablet):
        assert phone.get(f"{API}/uploads/{other['upload']['id']}").status_code == 404
        assert phone.get(f"{API}/imports/{other['batch']['id']}").status_code == 404
        assert phone.delete(f"{API}/uploads/{other['upload']['id']}").status_code == 404
        assert phone.post(f"{API}/uploads/{other['upload']['id']}/complete").status_code == 404
    # The list of imports, and everything else about the history, stays closed.
    for path in (
        "imports",
        "history/coverage?from=2026-01-01&to=2026-01-31",
        "history/tiles/1/0/0.mvt",
        "history/segments/tiles/1/0/0.mvt",
        "home-periods",
        "trips",
    ):
        assert phone.get(f"{API}/{path}").status_code == 401, path


def test_another_accounts_token_finds_nothing(people):
    alice, bob = people
    _t, alices = upload_token(alice, scopes=WITH_IMPORTS)
    _t, bobs = upload_token(bob, scopes=WITH_IMPORTS)
    sent = upload(companion(alices), b'{"SYNTHETIC": 3}')
    thief = companion(bobs)
    assert thief.get(f"{API}/uploads/{sent['upload']['id']}").status_code == 404
    assert thief.get(f"{API}/imports/{sent['batch']['id']}").status_code == 404
    assert thief.delete(f"{API}/uploads/{sent['upload']['id']}").status_code == 404


def test_a_token_without_the_scope_gets_403(people):
    alice, _bob = people
    _t, secret = upload_token(alice)  # a new token's default: photos and trips_read
    phone = companion(secret)
    web = upload(browser(alice), b'{"SYNTHETIC": 4}')
    for method, path in (
        ("POST", f"{API}/uploads"),
        ("GET", f"{API}/uploads/{web['upload']['id']}"),
        ("PUT", f"{API}/uploads/{web['upload']['id']}/chunks/0"),
        ("POST", f"{API}/uploads/{web['upload']['id']}/complete"),
        ("DELETE", f"{API}/uploads/{web['upload']['id']}"),
        ("GET", f"{API}/imports/{web['batch']['id']}"),
    ):
        response = phone.generic(method, path, "{}", content_type="application/json")
        assert response.status_code == 403, (method, path)
    # A browser and an OIDC bearer aren't asked for a scope: the browser still uploads.
    assert start(browser(alice), b"x" * 10).status_code == 201


def test_a_revoked_token_gets_401(people):
    alice, _bob = people
    _t, secret = upload_token(alice, scopes=WITH_IMPORTS, revoked=True)
    assert start(companion(secret), b"x" * 10).status_code == 401


# --- Revocation ----------------------------------------------------------------------------------


def test_revoking_stops_open_uploads_and_batches_not_yet_started(people, bulk):
    alice, _bob = people
    token, secret = upload_token(alice, scopes=WITH_IMPORTS)
    phone = companion(secret)
    data = timeline()
    queued = upload(phone, data)
    open_ = start(phone, b'{"SYNTHETIC": 5}').json()
    web = upload(browser(alice), b'{"SYNTHETIC": 6}')
    response = browser(alice).post(f"{API}/upload-tokens/{token.pk}/revoke")
    assert response.status_code == 200
    with as_owner():
        assert UploadSession.objects.get(pk=open_["id"]).status == "aborted"
        failed = ImportBatch.objects.get(pk=queued["batch"]["id"])
        assert (failed.status, failed.error) == ("failed", uploads.REVOKED)
        assert ImportBatch.objects.get(pk=web["batch"]["id"]).status == "queued"
    # The queued job then finds nothing to do: no raw file archived, no history.
    run_worker(alice, queued["upload"]["id"])
    with as_owner():
        assert ImportBatch.objects.get(pk=queued["batch"]["id"]).raw_file_id is None
        assert not RawFile.objects.filter(owner=alice).exists()
    assert history_of(alice) == ([], [])
    assert not list((bulk / "uploads" / str(alice.pk)).glob(f"{queued['upload']['id']}*"))
    assert phone.get(f"{API}/uploads/{open_['id']}").status_code == 401


def test_a_batch_whose_token_was_revoked_after_completion_never_runs(people):
    """Revoked by another path (the account command) after the stop ran: the worker checks."""
    alice, _bob = people
    token, secret = upload_token(alice, scopes=WITH_IMPORTS)
    sent = upload(companion(secret), timeline())
    with as_owner():
        UploadToken.objects.filter(pk=token.pk).update(revoked_at="2026-12-01T00:00:00Z")
    batch = run_worker(alice, sent["upload"]["id"])
    assert (batch.status, batch.error) == ("failed", uploads.REVOKED)
    assert history_of(alice) == ([], [])


def test_a_revoked_tokens_upload_cant_be_completed(people):
    alice, _bob = people
    token, secret = upload_token(alice, scopes=WITH_IMPORTS)
    phone = companion(secret)
    data = b'{"SYNTHETIC": 7}'
    created = start(phone, data).json()
    send_all(phone, created["id"], data)
    with as_owner():
        UploadToken.objects.filter(pk=token.pk).update(revoked_at="2026-12-01T00:00:00Z")
    assert phone.post(f"{API}/uploads/{created['id']}/complete").status_code == 401
    # Nor by the account's browser in its place (row-level security, history 0017).
    assert browser(alice).post(f"{API}/uploads/{created['id']}/complete").status_code == 409
    with as_owner():
        assert UploadSession.objects.get(pk=created["id"]).status == "open"
        assert not ImportBatch.objects.filter(owner=alice).exists()
