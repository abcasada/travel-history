"""Basic photos (work-order item 31, D-220) for every actor of the synthetic family
(tests/permissions/conftest.py): permissions.md §6.3 rows "Photos: upload", "Photo files: view",
"Trip cover: choose", checked

1. at the SQL level as `travel_app` with the actor's RLS context, and through travel.core.policy
   (the same harness as test_matrix.py);
2. through the API, every new endpoint (404 for what the caller can't see, 403 for a visible
   thing they may not change, 401 signed out or deactivated).
"""

import hashlib
import uuid

import pytest
from django.contrib.auth.models import AnonymousUser

from tests.helpers import as_owner
from tests.permissions.test_matrix import _rolled_back, inserts, sees, uid
from tests.permissions.test_trips_api import ACTORS, API, as_actor, call, trip_path
from travel.core import policy
from travel.core.rls import set_context
from travel.media.models import Media, PhotoUpload
from travel.trips.models import Trip, TripParticipant

pytestmark = pytest.mark.django_db

T, F = True, False
R = (401, 401)  # ivan (deactivated) and anonymous


@pytest.fixture(autouse=True)
def bulk(settings, tmp_path):
    """The fixture's photos get real (synthetic) files to serve."""
    settings.BULK_DIR = tmp_path
    settings.TRAVEL_UPLOAD_CHUNK_BYTES = 1024
    (tmp_path / "media" / "x").mkdir(parents=True)
    for name in ("bob.webp", "alice.webp"):
        (tmp_path / "media" / "x" / name).write_bytes(b"RIFF\x00\x00\x00\x00WEBPSYNTHETIC")
    return tmp_path


def _bobs_upload(f, trip=None) -> PhotoUpload:
    from travel.media import uploads

    with as_owner():
        upload = PhotoUpload.objects.create(
            owner=f.bob, trip=trip or f.trips["family"], total_size=10, chunk_size=1024
        )
    uploads.part_path(upload).parent.mkdir(parents=True, exist_ok=True)
    uploads.part_path(upload).touch()
    return upload


def _with_bobs_upload(f, probe):
    """Run probe(upload) with an upload of Bob's in place, in a savepoint always rolled back."""
    return _rolled_back(lambda: probe(_bobs_upload(f)))


def _without_bob(f, probe):
    def run():
        with as_owner():
            TripParticipant.objects.filter(pk=f.bob_participation_pk).delete()
        return probe()

    return _rolled_back(run)


def _upload_row(f, a, vis):
    return PhotoUpload.objects.create(
        owner_id=uid(f, a), trip=f.trips[vis], total_size=10, chunk_size=1024
    )


def _cover(f, vis, media):
    return _rolled_back(
        lambda: Trip.objects.filter(pk=f.trips[vis].pk).update(cover_media=media) == 1
    )


# name -> (sql probe(f, actor), policy probe(f, user) or None)
ACTIONS = {
    "start_photo_upload:family": (
        lambda f, a: inserts(lambda: _upload_row(f, a, "family")),
        lambda f, u: policy.can_contribute(u, f.trips["family"]),
    ),
    "start_photo_upload:participants": (
        lambda f, a: inserts(lambda: _upload_row(f, a, "participants")),
        lambda f, u: policy.can_contribute(u, f.trips["participants"]),
    ),
    "start_photo_upload:private": (
        lambda f, a: inserts(lambda: _upload_row(f, a, "private")),
        lambda f, u: policy.can_contribute(u, f.trips["private"]),
    ),
    # Someone else's upload in progress: only its uploader sees or changes it.
    "view_bobs_photo_upload": (
        lambda f, a: _with_bobs_upload(f, lambda up: sees(PhotoUpload, up.pk)),
        None,
    ),
    "update_bobs_photo_upload": (
        lambda f, a: _with_bobs_upload(
            f, lambda up: PhotoUpload.objects.filter(pk=up.pk).update(status="aborted") == 1
        ),
        None,
    ),
    "delete_bobs_photo_upload": (
        lambda f, a: _with_bobs_upload(
            f, lambda up: PhotoUpload.objects.filter(pk=up.pk)._raw_delete("default") > 0
        ),
        None,
    ),
    # The processed photo is recorded as its uploader: the contribution rule.
    "add_photo:family": (
        lambda f, a: inserts(
            lambda: Media.objects.create(
                trip=f.trips["family"], author_id=uid(f, a), display_path="x/new.webp"
            )
        ),
        lambda f, u: policy.can_contribute(u, f.trips["family"]),
    ),
    "add_photo_after_removal:family": (
        lambda f, a: _without_bob(
            f,
            lambda: (
                Media.objects.create(
                    trip=f.trips["family"], author_id=uid(f, a), display_path="x/new.webp"
                )
                is not None
            ),
        ),
        None,
    ),
    # Serving reads the row through the trip's visibility.
    "view_bobs_photo:family": (
        lambda f, a: sees(Media, f.bob_photo.pk),
        lambda f, u: policy.can_view_trip(u, f.trips["family"]),
    ),
    "view_alices_photo:private": (
        lambda f, a: sees(Media, f.alice_private_photo.pk),
        lambda f, u: policy.can_view_trip(u, f.trips["private"]),
    ),
    "view_bobs_photo_after_removal:family": (
        lambda f, a: _without_bob(f, lambda: sees(Media, f.bob_photo.pk)),
        None,
    ),
    # Cover: core editors only, and only a photo of the trip itself (any contributor's).
    "set_cover_participants_photo:family": (
        lambda f, a: _cover(f, "family", f.bob_photo),
        lambda f, u: policy.can_edit_trip_core(u, f.trips["family"]),
    ),
    "clear_cover:family": (
        lambda f, a: _cover(f, "family", None),
        lambda f, u: policy.can_edit_trip_core(u, f.trips["family"]),
    ),
    "set_cover_own_photo:private": (
        lambda f, a: _cover(f, "private", f.alice_private_photo),
        lambda f, u: policy.can_edit_trip_core(u, f.trips["private"]),
    ),
}

MATRIX = {
    # admin, alice, bob, carol, victor, ivan, anon
    "start_photo_upload:family":            (F, T, T, F, F, F, F),
    "start_photo_upload:participants":      (F, T, T, F, F, F, F),
    "start_photo_upload:private":           (F, T, F, F, F, F, F),
    "view_bobs_photo_upload":               (F, F, T, F, F, F, F),
    "update_bobs_photo_upload":             (F, F, T, F, F, F, F),
    "delete_bobs_photo_upload":             (F, F, T, F, F, F, F),
    "add_photo:family":                     (F, T, T, F, F, F, F),
    "add_photo_after_removal:family":       (F, T, F, F, F, F, F),
    "view_bobs_photo:family":               (T, T, T, T, T, F, F),
    "view_alices_photo:private":            (F, T, F, F, F, F, F),
    "view_bobs_photo_after_removal:family": (T, T, T, T, T, F, F),
    "set_cover_participants_photo:family":  (T, T, F, F, F, F, F),
    "clear_cover:family":                   (T, T, F, F, F, F, F),
    "set_cover_own_photo:private":          (F, T, F, F, F, F, F),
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
def test_photo_matrix(scenario, action, actor_name, expected):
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


# --- Through the API ---------------------------------------------------------------------------


def _upload_path(f, suffix=""):
    return f"{API}/photos/uploads/{f.bobs_upload.pk}{suffix}"


def _chunk(client, path):
    return client.put(
        path,
        b"x" * 10,
        content_type="application/octet-stream",
        HTTP_X_CHUNK_SHA256=hashlib.sha256(b"x" * 10).hexdigest(),
    )


# name -> (method, path(f), body(f) or None, expected status per actor in ACTORS order)
CASES = {
    "create_upload:family": (
        "POST", lambda f: trip_path(f, "family", "/photos/uploads"), lambda f: {"size": 10},
        (403, 201, 201, 403, 403, *R),
    ),
    "create_upload:participants": (
        "POST", lambda f: trip_path(f, "participants", "/photos/uploads"), lambda f: {"size": 10},
        (404, 201, 201, 404, 404, *R),
    ),
    "create_upload:private": (
        "POST", lambda f: trip_path(f, "private", "/photos/uploads"), lambda f: {"size": 10},
        (404, 201, 404, 404, 404, *R),
    ),
    "create_upload:missing_trip": (
        "POST", lambda f: f"{API}/trips/999999/photos/uploads", lambda f: {"size": 10},
        (404, 404, 404, 404, 404, *R),
    ),
    "get_bobs_upload": ("GET", _upload_path, None, (404, 404, 200, 404, 404, *R)),
    "complete_bobs_upload": (
        "POST", lambda f: _upload_path(f, "/complete"), None, (404, 404, 409, 404, 404, *R)
    ),
    "abort_bobs_upload": ("DELETE", _upload_path, None, (404, 404, 204, 404, 404, *R)),
    "get_missing_upload": (
        "GET", lambda f: f"{API}/photos/uploads/{uuid.uuid4()}", None, (404, 404, 404, 404, 404, *R)
    ),
    "display:bobs_family_photo": (
        "GET", lambda f: f"{API}/media/{f.bob_photo.pk}/display", None,
        (200, 200, 200, 200, 200, *R),
    ),
    "display:alices_private_photo": (
        "GET", lambda f: f"{API}/media/{f.alice_private_photo.pk}/display", None,
        (404, 200, 404, 404, 404, *R),
    ),
    "thumb:alices_private_photo": (
        "GET", lambda f: f"{API}/media/{f.alice_private_photo.pk}/thumb", None,
        (404, 404, 404, 404, 404, *R),  # no thumbnail file: 404 even for alice
    ),
    "display:missing_photo": (
        "GET", lambda f: f"{API}/media/999999/display", None, (404, 404, 404, 404, 404, *R)
    ),
    "cover:family_bobs_photo": (
        "PUT", lambda f: trip_path(f, "family", "/cover"), lambda f: {"media_id": f.bob_photo.pk},
        (200, 200, 403, 403, 403, *R),
    ),
    "cover:family_clear": (
        "PUT", lambda f: trip_path(f, "family", "/cover"), lambda f: {"media_id": None},
        (200, 200, 403, 403, 403, *R),
    ),
    "cover:family_other_trips_photo": (
        "PUT", lambda f: trip_path(f, "family", "/cover"),
        lambda f: {"media_id": f.alice_private_photo.pk},
        (422, 422, 403, 403, 403, *R),
    ),
    "cover:private_own_photo": (
        "PUT", lambda f: trip_path(f, "private", "/cover"),
        lambda f: {"media_id": f.alice_private_photo.pk},
        (404, 200, 404, 404, 404, *R),
    ),
}  # fmt: skip


@pytest.mark.parametrize(
    ("name", "actor", "expected"),
    [
        pytest.param(name, actor, status, id=f"{name}-{actor}")
        for name, (_, _, _, row) in CASES.items()
        for actor, status in zip(ACTORS, row, strict=True)
    ],
)
def test_photo_api(client, scenario, name, actor, expected):
    f = scenario
    f.bobs_upload = _bobs_upload(f)
    method, path, body, _ = CASES[name]
    response = call(as_actor(client, f, actor), method, path(f), body(f) if body else None)
    assert response.status_code == expected, response.content[:300]


@pytest.mark.parametrize("actor", ACTORS)
def test_chunks_only_for_the_uploader(client, scenario, actor):
    f = scenario
    f.bobs_upload = _bobs_upload(f)
    response = _chunk(as_actor(client, f, actor), _upload_path(f, "/chunks/0"))
    expected = {"bob": 200, "ivan": 401, "anon": 401}.get(actor, 404)
    assert response.status_code == expected, response.content[:300]


def test_served_files_are_private_and_never_paths(client, scenario):
    f = scenario
    response = call(as_actor(client, f, "carol"), "GET", f"{API}/media/{f.bob_photo.pk}/display")
    assert response["Cache-Control"].startswith("private")
    assert b"".join(response.streaming_content).startswith(b"RIFF")
    rows = call(client, "GET", trip_path(f, "family", "/media")).json()
    assert "x/bob.webp" not in str(rows)


def test_removed_participant_keeps_reading_but_cannot_add(client, scenario):
    """Bob, removed from the family trip, still sees it and its photos (family visibility),
    like his notes and tracks (item 13), but can't add photos; the owner may delete his photo
    (Q-16)."""
    f = scenario
    with as_owner():
        TripParticipant.objects.filter(pk=f.bob_participation_pk).delete()
    as_actor(client, f, "bob")
    assert call(client, "GET", f"{API}/media/{f.bob_photo.pk}/display").status_code == 200
    created = call(client, "POST", trip_path(f, "family", "/photos/uploads"), {"size": 10})
    assert created.status_code == 403
    as_actor(client, f, "alice")
    assert call(client, "DELETE", f"{API}/media/{f.bob_photo.pk}").status_code == 204


def test_an_upload_fails_if_the_uploader_was_removed_meanwhile(client, scenario):
    """Processing records the photo as the uploader under RLS: a participant removed while the
    photo was on its way gets a clear failure, not a photo."""
    from tests import photo_data
    from travel.media import uploads

    f = scenario
    upload = _bobs_upload(f)
    with as_owner():
        PhotoUpload.objects.filter(pk=upload.pk).update(status="processing")
        TripParticipant.objects.filter(pk=f.bob_participation_pk).delete()
    uploads.part_path(upload).write_bytes(photo_data.jpeg(size=(64, 48)))
    uploads.process_photo(str(upload.pk), f.bob.pk)
    with as_owner():
        upload.refresh_from_db()
        assert upload.status == "failed"
        assert upload.error == "you can no longer add photos to this trip"
        assert not Media.objects.filter(author=f.bob).exclude(pk=f.bob_photo.pk).exists()
