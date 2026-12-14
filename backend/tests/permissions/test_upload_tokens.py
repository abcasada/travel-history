"""The companion's upload tokens (work-order item 32b, D-290) for every actor of the synthetic
family (tests/permissions/conftest.py): permissions.md §6.3 rows "Upload tokens" and "Photos:
upload with an upload token".

1. Managing tokens, at the SQL level as `travel_app` (with the policy layer) and through the API.
2. The token's own row-level-security context (`app.upload_token_id`, media migration 0005):
   every table it isn't given is empty and closed to writes; the ones it is given show only
   what an upload needs, and only while the token is live.
"""

import pytest
from django.contrib.auth.models import AnonymousUser
from django.db import connection
from django.utils import timezone

from tests.factories import UserFactory, upload_token
from tests.helpers import as_owner
from tests.permissions.test_matrix import _rolled_back, deletes, inserts, sees, uid, updates
from tests.permissions.test_rls_coverage import UPLOAD_TOKEN_OPEN, _tables
from tests.permissions.test_trips_api import ACTORS, API, as_actor, call
from travel.accounts.models import Role, UploadToken, User
from travel.core import policy
from travel.core.rls import set_context
from travel.history.models import ImportBatch, UploadSession
from travel.media.models import Media, PhotoUpload
from travel.trips.models import Trip, TripNote, TripParticipant

pytestmark = pytest.mark.django_db

T, F = True, False


def _alices_token(f):
    token, _secret = upload_token(f.alice, "Alice's phone")
    return token


def _new_token(f, a):
    return UploadToken.objects.create(
        user_id=uid(f, a), name="phone", token_prefix="upl_abcd", token_hash="e" * 64
    )


# --- 1. Managing tokens ------------------------------------------------------------------------

# name -> (sql probe(f, actor), policy probe(f, user) or None)
ACTIONS = {
    "view_alices_token": (lambda f, a: sees(UploadToken, _alices_token(f).pk), None),
    "create_own_token": (
        lambda f, a: inserts(lambda: _new_token(f, a)),
        lambda f, u: policy.can_create_upload_token(u),
    ),
    "revoke_alices_token": (
        lambda f, a: updates(UploadToken, _alices_token(f).pk, revoked_at=timezone.now()),
        lambda f, u: policy.can_revoke_upload_token(u, _alices_token(f)),
    ),
    "delete_alices_token": (lambda f, a: deletes(UploadToken, _alices_token(f).pk), None),
}

MATRIX = {
    # admin, alice, bob, carol, victor, ivan, anon
    "view_alices_token":   (F, T, F, F, F, F, F),
    "create_own_token":    (T, T, T, T, F, F, F),
    "revoke_alices_token": (F, T, F, F, F, F, F),
    "delete_alices_token": (F, F, F, F, F, F, F),  # revoked, never deleted
}  # fmt: skip


def test_every_action_has_a_matrix_row():
    assert set(ACTIONS) == set(MATRIX)


@pytest.mark.parametrize(
    ("action", "actor_name", "expected"),
    [
        pytest.param(action, actor, expected, id=f"{action}-{actor}")
        for action, row in MATRIX.items()
        for actor, expected in zip(ACTORS, row, strict=True)
    ],
)
def test_token_matrix(scenario, action, actor_name, expected):
    f = scenario
    actor = getattr(f, actor_name)
    sql_probe, policy_probe = ACTIONS[action]
    set_context(actor.pk if actor else None)
    assert sql_probe(f, actor) is expected, f"SQL/RLS layer: {action} by {actor_name}"
    if policy_probe is not None:
        user = actor if actor else AnonymousUser()
        if actor is not None:
            with as_owner():
                user.refresh_from_db()
        assert bool(policy_probe(f, user)) is expected, f"policy layer: {action} by {actor_name}"


def test_a_token_identity_is_fixed_and_a_revocation_final(scenario):
    f = scenario
    token = _alices_token(f)
    set_context(f.alice.pk)
    assert updates(UploadToken, token.pk, name="renamed")
    assert not updates(UploadToken, token.pk, token_hash="f" * 64)
    assert not updates(UploadToken, token.pk, scopes=["photos"])
    assert updates(UploadToken, token.pk, revoked_at=timezone.now())
    with as_owner():
        UploadToken.objects.filter(pk=token.pk).update(revoked_at=timezone.now())
    assert not updates(UploadToken, token.pk, revoked_at=None)
    with as_owner():
        assert not _rolled_back(
            lambda: UploadToken.objects.create(
                user=f.alice, name="x", token_prefix="upl_x", token_hash="not-a-hash"
            )
        )


API_CASES = {
    "list": ("GET", lambda f: f"{API}/upload-tokens", None, (200, 200, 200, 200, 200, 401, 401)),
    "create": (
        "POST", lambda f: f"{API}/upload-tokens", {"name": "Synthetic phone"},
        (201, 201, 201, 201, 403, 401, 401),
    ),
    "revoke_alices": (
        "POST", lambda f: f"{API}/upload-tokens/{f.alices_token.pk}/revoke", None,
        (404, 200, 404, 404, 404, 401, 401),
    ),
}  # fmt: skip


@pytest.mark.parametrize(
    ("case", "actor_name", "expected"),
    [
        pytest.param(case, actor, expected, id=f"{case}-{actor}")
        for case, (_m, _p, _b, row) in API_CASES.items()
        for actor, expected in zip(ACTORS, row, strict=True)
    ],
)
def test_token_api(scenario, client, case, actor_name, expected):
    f = scenario
    f.alices_token = _alices_token(f)
    method, path, body, _row = API_CASES[case]
    response = call(as_actor(client, f, actor_name), method, path(f), body)
    assert response.status_code == expected, response.content
    if case == "list" and expected == 200:
        mine = {row["id"] for row in response.json()}
        assert (f.alices_token.pk in mine) is (actor_name == "alice")
        assert all("token" not in row and "token_hash" not in row for row in response.json())


def test_a_new_token_is_shown_once_with_its_pairing_link(scenario, client):
    f = scenario
    response = call(as_actor(client, f, "bob"), "POST", f"{API}/upload-tokens", {"name": "P"})
    created = response.json()
    secret = created["token"]
    assert secret.startswith("upl_") and len(secret) == 47
    assert created["device"]["token_prefix"] == secret[:8]
    assert created["pair_link"].startswith("com.adamcasada.travel:/pair?server=")
    assert created["pair_link"].endswith(f"&token={secret}")
    assert created["pair_qr"].startswith("data:image/svg+xml;base64,")
    listed = call(client, "GET", f"{API}/upload-tokens").content.decode()
    assert secret not in listed and secret[8:] not in listed


def test_a_member_has_at_most_the_configured_live_tokens(scenario, client, settings):
    settings.UPLOAD_TOKEN_MAX_PER_USER = 2
    as_actor(client, scenario, "carol")
    for _ in range(2):
        assert call(client, "POST", f"{API}/upload-tokens", {"name": "P"}).status_code == 201
    assert call(client, "POST", f"{API}/upload-tokens", {"name": "P"}).status_code == 409


# --- 2. The token's own context ----------------------------------------------------------------


def _as_token(user: User, token: UploadToken) -> None:
    set_context(user.pk, upload_token=token.pk)


def _count(table: str) -> int:
    with connection.cursor() as cursor:
        # Table names come from the catalog, never from input.
        cursor.execute(f"SELECT count(*) FROM {connection.ops.quote_name(table)}")  # noqa: S608
        return cursor.fetchone()[0]


def _rls_tables() -> list[str]:
    return sorted(name for name, rls in _tables().items() if rls)


@pytest.mark.parametrize(
    "scopes", [["photos"], ["photos", "trips_read"], ["photos", "trips_read", "imports"]]
)
def test_every_other_table_is_empty_to_a_token(scenario, scopes):
    """Alice can read rows in nearly every table; her token reads none outside its own, with or
    without the trip picker's scope (which opens only the view `trips_companiontrip`, D-390) or
    the imports scope (its own import uploads and their batches, D-430: none here)."""
    f = scenario
    token, _ = upload_token(f.alice, scopes=scopes)
    with as_owner():
        _import(f.alice)  # a browser upload and its batch, to prove the token can't see them
    set_context(f.alice.pk)
    as_herself = {table: _count(table) for table in _rls_tables()}
    _as_token(f.alice, token)
    as_token = {table: _count(table) for table in _rls_tables()}
    closed = {t: n for t, n in as_token.items() if t not in UPLOAD_TOKEN_OPEN}
    assert set(closed.values()) == {0}
    assert as_token["history_uploadsession"] == as_token["history_importbatch"] == 0
    assert as_herself["history_uploadsession"] > 0 and as_herself["history_importbatch"] > 0
    for table in ("history_rawfile", "history_locationpoint", "history_timelinesegment"):
        assert as_herself[table] > 0 and as_token[table] == 0, table
    # The probe means something: most of those tables do have rows Alice reads herself.
    assert sum(1 for t in closed if as_herself[t] > 0) >= 25
    assert _count("accounts_userdirectory") == 0
    assert _count("trips_companiontrip") == (4 if "trips_read" in scopes else 0)


def _photo_limit(trip_id: int):
    with connection.cursor() as cursor:
        cursor.execute("SELECT app.upload_token_photo_limit(%s)", [trip_id])
        return cursor.fetchone()[0]


@pytest.mark.parametrize(
    ("actor_name", "trips"),
    [
        ("alice", {"private", "participants", "family", "public"}),
        ("bob", {"participants", "family", "public"}),  # a participant, but can't see private
        ("carol", set()),  # sees the family trip, adds nothing to it
        ("admin", {"admin_private"}),
    ],
)
def test_a_token_learns_only_the_photo_limit_of_trips_it_may_add_photos_to(
    scenario, actor_name, trips
):
    """The upload check reads one number through `app.upload_token_photo_limit` (trips 0017,
    D-410), not the trip row, for exactly the trips the account may add photos to."""
    f = scenario
    actor = getattr(f, actor_name)
    token, _ = upload_token(actor)
    _as_token(actor, token)
    every = {vis: trip.pk for vis, trip in f.trips.items()} | {
        "admin_private": f.admin_private_trip.pk
    }
    limits = {vis: _photo_limit(pk) for vis, pk in every.items()}
    assert {vis for vis, limit in limits.items() if limit is not None} == trips
    with as_owner():
        expected = dict(Trip.objects.values_list("pk", "photo_limit_per_contributor"))
    for vis in trips:
        assert limits[vis] == expected[every[vis]]
        assert policy.can_add_photos_with_token(actor, token, every[vis])
    for vis in set(every) - trips:
        assert not policy.can_add_photos_with_token(actor, token, every[vis])


def test_a_token_reads_no_trip_row_or_column(scenario):
    """Since D-290 a live token could SELECT whole rows of the trips it may add photos to, notes
    included; no endpoint showed them, and now the database doesn't either (D-410)."""
    f = scenario
    token, _ = upload_token(f.alice)
    with as_owner():
        Trip.objects.filter(pk=f.trips["family"].pk).update(notes="Synthetic private note")
    _as_token(f.alice, token)
    with connection.cursor() as cursor:
        cursor.execute("SELECT id, title, notes FROM trips_trip")
        assert cursor.fetchall() == []
        cursor.execute(
            "SELECT count(*) FROM trips_trip WHERE notes LIKE %s", ["%Synthetic private%"]
        )
        assert cursor.fetchone()[0] == 0
    assert not sees(Trip, f.trips["family"].pk)
    # Outside the token context the same account reads them as before.
    set_context(f.alice.pk)
    assert sees(Trip, f.trips["family"].pk)
    # And the lookup answers nothing to a browser session (it is the token's alone).
    assert _photo_limit(f.trips["family"].pk) is None


def test_a_revoked_token_learns_no_photo_limit(scenario):
    f = scenario
    fam = f.trips["family"].pk
    revoked, _ = upload_token(f.alice, revoked=True)
    _as_token(f.alice, revoked)
    assert _photo_limit(fam) is None


def test_a_token_reads_only_its_own_account_and_photos(scenario):
    f = scenario
    token, _ = upload_token(f.bob)
    other, _ = upload_token(f.bob, "tablet")
    _as_token(f.bob, token)
    assert list(User.objects.values_list("pk", flat=True)) == [f.bob.pk]
    assert list(UploadToken.objects.values_list("pk", flat=True)) == [token.pk]
    assert not sees(UploadToken, other.pk)
    assert list(Media.objects.values_list("pk", flat=True)) == [f.bob_photo.pk]


def test_a_token_writes_nothing_but_its_uploads(scenario):
    f = scenario
    token, _ = upload_token(f.alice)
    fam = f.trips["family"]
    _as_token(f.alice, token)
    assert not updates(Trip, fam.pk, title="changed")
    assert not deletes(Trip, fam.pk)
    assert not updates(User, f.alice.pk, display_name="changed")
    assert not inserts(lambda: TripNote.objects.create(trip=fam, author=f.alice, body="x"))
    assert not inserts(
        lambda: Media.objects.create(trip=fam, author=f.alice, display_path="x/new.webp")
    )
    assert not inserts(
        lambda: UploadToken.objects.create(
            user=f.alice, name="x", token_prefix="upl_x", token_hash="d" * 64
        )
    )
    # Its own row: the last use (and nothing about its identity).
    assert updates(UploadToken, token.pk, last_used_at=timezone.now())


def _upload(f, owner, trip, token=None):
    return PhotoUpload.objects.create(
        owner=owner,
        trip=trip,
        total_size=10,
        chunk_size=1024,
        origin="upload_token" if token else "session",
        upload_token=token,
    )


def test_a_token_starts_uploads_only_in_its_own_name(scenario):
    f = scenario
    token, _ = upload_token(f.bob)
    other, _ = upload_token(f.bob, "tablet")
    fam = f.trips["family"]
    _as_token(f.bob, token)
    assert inserts(lambda: _upload(f, f.bob, fam, token))
    assert not inserts(lambda: _upload(f, f.bob, fam))  # as if from the browser
    assert not inserts(lambda: _upload(f, f.bob, fam, other))
    assert not inserts(lambda: _upload(f, f.bob, f.trips["private"], token))
    # A browser session can't start one in a token's name.
    set_context(f.bob.pk)
    assert not inserts(lambda: _upload(f, f.bob, fam, token))
    assert inserts(lambda: _upload(f, f.bob, fam))


def test_a_token_sees_and_changes_only_its_own_uploads(scenario):
    f = scenario
    token, _ = upload_token(f.bob)
    other, _ = upload_token(f.bob, "tablet")
    fam = f.trips["family"]
    with as_owner():
        mine = _upload(f, f.bob, fam, token)
        tablets = _upload(f, f.bob, fam, other)
        browsers = _upload(f, f.bob, fam)
    _as_token(f.bob, token)
    assert list(PhotoUpload.objects.values_list("pk", flat=True)) == [mine.pk]
    assert updates(PhotoUpload, mine.pk, received_bytes=5)
    for upload in (tablets, browsers):
        assert not updates(PhotoUpload, upload.pk, status="aborted")
        assert not deletes(PhotoUpload, upload.pk)
    # The browser session sees all of Bob's.
    set_context(f.bob.pk)
    assert PhotoUpload.objects.count() == 3


def test_a_revoked_token_sees_and_changes_nothing(scenario):
    f = scenario
    token, _ = upload_token(f.bob)
    fam = f.trips["family"]
    with as_owner():
        upload = _upload(f, f.bob, fam, token)
        UploadToken.objects.filter(pk=token.pk).update(revoked_at=timezone.now())
    _as_token(f.bob, token)
    assert {table: _count(table) for table in UPLOAD_TOKEN_OPEN} == dict.fromkeys(
        UPLOAD_TOKEN_OPEN, 0
    )
    assert not updates(PhotoUpload, upload.pk, received_bytes=5)
    assert not inserts(lambda: _upload(f, f.bob, fam, token))
    with as_owner():
        token.refresh_from_db()
    assert not policy.can_use_upload_token(f.bob, token)


def test_a_revoked_tokens_upload_can_stop_but_never_finish(scenario):
    """The worker runs as the owner without the token: after a revocation it may fail or abort
    the upload, not mark it done."""
    f = scenario
    token, _ = upload_token(f.bob)
    with as_owner():
        upload = _upload(f, f.bob, f.trips["family"], token)
    set_context(f.bob.pk)
    assert updates(PhotoUpload, upload.pk, status="done")  # live: the worker may finish it
    with as_owner():
        UploadToken.objects.filter(pk=token.pk).update(revoked_at=timezone.now())
    set_context(f.bob.pk)
    assert not updates(PhotoUpload, upload.pk, status="done")
    assert not updates(PhotoUpload, upload.pk, status="processing")
    assert updates(PhotoUpload, upload.pk, status="failed")
    assert updates(PhotoUpload, upload.pk, status="aborted")


def test_a_token_for_a_removed_participant_adds_nothing_to_that_trip(scenario):
    f = scenario
    token, _ = upload_token(f.bob)
    fam = f.trips["family"]
    with as_owner():
        TripParticipant.objects.filter(pk=f.bob_participation_pk).delete()
    _as_token(f.bob, token)
    assert not sees(Trip, fam.pk)
    assert not inserts(lambda: _upload(f, f.bob, fam, token))
    assert not policy.can_add_photos_with_token(f.bob, token, fam.pk)
    assert _photo_limit(fam.pk) is None


def test_an_inactive_or_viewer_accounts_token_sees_nothing(scenario):
    f = scenario
    ivans, _ = upload_token(f.ivan)
    _as_token(f.ivan, ivans)
    assert _count("accounts_user") == _count("trips_trip") == 0
    bobs, _ = upload_token(f.bob)
    with as_owner():
        User.objects.filter(pk=f.bob.pk).update(role=Role.VIEWER)
    _as_token(f.bob, bobs)
    assert _count("trips_trip") == 0  # Viewers add no photos
    assert not inserts(lambda: _upload(f, f.bob, f.trips["family"], bobs))


# --- 3. Import uploads with the `imports` scope (history migration 0017, D-430) ----------------

IMPORTS = ["photos", "trips_read", "imports"]


def _import(owner, token=None, status="open"):
    """An import upload and the batch its completion made, as the browser or a token made them."""
    batch = ImportBatch.objects.create(owner=owner, kind="google_timeline", upload_token=token)
    return UploadSession.objects.create(
        owner=owner,
        filename="Timeline.json",
        kind="google_timeline",
        total_size=10,
        chunk_size=1024,
        status=status,
        uploaded_via="companion" if token else "web",
        upload_token=token,
        import_batch=batch,
    )


def _import_bytes():
    with connection.cursor() as cursor:
        cursor.execute("SELECT app.upload_token_import_bytes()")
        return cursor.fetchone()[0]


def test_a_token_with_imports_sees_and_changes_only_its_own_import_uploads(scenario):
    f = scenario
    token, _ = upload_token(f.bob, scopes=IMPORTS)
    other, _ = upload_token(f.bob, "tablet", scopes=IMPORTS)
    alices, _ = upload_token(f.alice, scopes=IMPORTS)
    with as_owner():
        mine = _import(f.bob, token)
        tablets = _import(f.bob, other)
        browsers = _import(f.bob)
        alice_s = _import(f.alice, alices)
    _as_token(f.bob, token)
    assert list(UploadSession.objects.values_list("pk", flat=True)) == [mine.pk]
    assert list(ImportBatch.objects.values_list("pk", flat=True)) == [mine.import_batch_id]
    assert updates(UploadSession, mine.pk, received_bytes=5)
    assert updates(UploadSession, mine.pk, status="aborted")
    for upload in (tablets, browsers, alice_s):
        assert not sees(UploadSession, upload.pk)
        assert not sees(ImportBatch, upload.import_batch_id)
        assert not updates(UploadSession, upload.pk, status="aborted")
        assert not deletes(UploadSession, upload.pk)
    # The batch is the worker's to change, as the owner without the token.
    assert not updates(ImportBatch, mine.import_batch_id, status="done")
    assert not deletes(ImportBatch, mine.import_batch_id)
    # The browser session sees all of Bob's.
    set_context(f.bob.pk)
    assert UploadSession.objects.count() == 3
    assert updates(ImportBatch, mine.import_batch_id, status="done")


def test_a_token_without_imports_sees_and_starts_no_import_upload(scenario):
    f = scenario
    token, _ = upload_token(f.bob)  # photos and trips_read
    with as_owner():
        own = _import(f.bob, token)
    _as_token(f.bob, token)
    assert UploadSession.objects.count() == ImportBatch.objects.count() == 0
    assert not updates(UploadSession, own.pk, status="aborted")
    assert not inserts(lambda: _import(f.bob, token))
    assert _import_bytes() is None


def test_import_uploads_start_only_in_their_own_name(scenario):
    f = scenario
    token, _ = upload_token(f.bob, scopes=IMPORTS)
    other, _ = upload_token(f.bob, "tablet", scopes=IMPORTS)
    _as_token(f.bob, token)
    assert inserts(lambda: _import(f.bob, token))
    assert not inserts(lambda: _import(f.bob))  # as if from the browser
    assert not inserts(lambda: _import(f.bob, other))
    assert not inserts(lambda: _import(f.alice, token))  # another account
    # A browser session can't start one in a token's name, nor the session as a browser one
    # claiming a phone (the check constraint).
    set_context(f.bob.pk)
    assert not inserts(lambda: _import(f.bob, token))
    assert inserts(lambda: _import(f.bob))
    assert not inserts(
        lambda: UploadSession.objects.create(
            owner=f.bob, filename="x", kind="gpx", total_size=1, chunk_size=1,
            uploaded_via="web", upload_token=token,
        )
    )  # fmt: skip


def test_a_revoked_tokens_import_upload_can_stop_but_never_complete(scenario):
    f = scenario
    token, _ = upload_token(f.bob, scopes=IMPORTS)
    with as_owner():
        upload = _import(f.bob, token)
    set_context(f.bob.pk)
    assert updates(UploadSession, upload.pk, status="complete")  # live
    with as_owner():
        UploadToken.objects.filter(pk=token.pk).update(revoked_at=timezone.now())
    set_context(f.bob.pk)
    assert not updates(UploadSession, upload.pk, status="complete")
    assert not updates(UploadSession, upload.pk, received_bytes=5)
    assert updates(UploadSession, upload.pk, status="aborted")
    _as_token(f.bob, token)
    assert UploadSession.objects.count() == ImportBatch.objects.count() == 0
    assert not inserts(lambda: _import(f.bob, token))
    assert _import_bytes() is None


def test_the_import_bytes_lookup_answers_only_a_live_token_with_the_scope(scenario):
    f = scenario
    token, _ = upload_token(f.alice, scopes=IMPORTS)
    with as_owner():
        _import(f.alice)  # 10 bytes open
        _import(f.alice, status="complete")  # not counted
        _import(f.bob)  # someone else's
    set_context(f.alice.pk)
    expected = sum(f.alice.raw_files.values_list("compressed_size", flat=True)) + 10
    assert _import_bytes() is None  # the browser counts with its own reads
    _as_token(f.alice, token)
    assert _import_bytes() == expected


def test_an_inactive_or_viewer_accounts_import_token_sees_nothing(scenario):
    f = scenario
    bobs, _ = upload_token(f.bob, scopes=IMPORTS)
    with as_owner():
        _import(f.bob, bobs)
        User.objects.filter(pk=f.bob.pk).update(role=Role.VIEWER)
    _as_token(f.bob, bobs)
    assert UploadSession.objects.count() == 1  # reads stay (is_family), as for photos
    assert not inserts(lambda: _import(f.bob, bobs))  # writes need can_create
    ivans, _ = upload_token(f.ivan, scopes=IMPORTS)
    with as_owner():
        _import(f.ivan, ivans)
    _as_token(f.ivan, ivans)
    assert UploadSession.objects.count() == ImportBatch.objects.count() == 0


# --- policy.can_import_with_token (item 43i) ---------------------------------------------------


@pytest.mark.parametrize(
    ("role", "scopes", "revoked", "other_owner", "expected"),
    [
        (Role.MEMBER, ["photos", "imports"], False, False, True),
        (Role.ADMIN, ["photos", "imports"], False, False, True),
        (Role.MEMBER, ["photos", "trips_read"], False, False, False),  # no imports scope
        (Role.MEMBER, ["photos", "imports"], True, False, False),  # revoked
        (Role.VIEWER, ["photos", "imports"], False, False, False),  # role can't import
        (Role.MEMBER, ["photos", "imports"], False, True, False),  # someone else's token
    ],
)
def test_can_import_with_token(role, scopes, revoked, other_owner, expected):

    with as_owner():
        user = UserFactory(role=role)
        owner = UserFactory(role=Role.MEMBER) if other_owner else user
        token, _secret = upload_token(owner, revoked=revoked, scopes=scopes)
    assert policy.can_import_with_token(user, token) is expected


@pytest.mark.parametrize(("role", "expected"), [(Role.MEMBER, True), (Role.VIEWER, False)])
def test_can_import_with_token_without_a_token_is_the_role(role, expected):

    with as_owner():
        user = UserFactory(role=role)
    assert policy.can_import_with_token(user, None) is expected
