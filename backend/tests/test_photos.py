"""Basic photos (work-order item 31, photos.md §16.1, D-220): re-encoding strips every kind of
metadata, keeps the capture time, bounds memory; uploads, limits, serving, cover, file cleanup
and the sweep. Per-actor permissions are in tests/permissions/test_photos_api.py."""

import datetime as dt
import hashlib
import io
import os
import time

import pytest
from django.test import Client
from PIL import Image

from tests import photo_data
from tests.factories import ParticipantFactory, TripFactory, user_with_person
from tests.helpers import as_owner
from travel.core import jobs
from travel.core.rls import rls_context
from travel.media import processing, store, sweep, uploads, zones
from travel.media.models import Media, PhotoUpload
from travel.trips.models import Place, Stop, Trip

pytestmark = pytest.mark.django_db

CHUNK = 4096
API = "/api/v1"


@pytest.fixture(autouse=True)
def bulk(settings, tmp_path):
    settings.BULK_DIR = tmp_path
    settings.TRAVEL_UPLOAD_CHUNK_BYTES = CHUNK
    return tmp_path


# --- Re-encoding: nothing of the original survives ---------------------------------------------


def _process(tmp_path, data: bytes, max_pixels=64_000_000) -> processing.Processed:
    path = tmp_path / "upload.part"
    path.write_bytes(data)
    return processing.process(path, max_pixels)


def assert_clean(data: bytes):
    """A WebP made of pixels alone: only a VP8/VP8L chunk, no marker, nothing in `info`."""
    assert processing.webp_chunks(data) <= {b"VP8 ", b"VP8L"}
    for marker in photo_data.MARKERS:
        assert marker.encode() not in data
    for needle in (b"Exif", b"EXIF", b"XMP", b"ICCP", b"8BIM", b"GPS", b"<x:xmpmeta"):
        assert needle not in data
    with Image.open(io.BytesIO(data)) as img:
        assert img.format == "WEBP"
        assert not img.getexif()
        assert not {"exif", "xmp", "icc_profile", "comment", "XML:com.adobe.xmp"} & set(img.info)


@pytest.mark.parametrize(
    ("make", "markers_expected"),
    [
        (photo_data.jpeg, photo_data.MARKERS),
        (photo_data.heic, tuple(m for m in photo_data.MARKERS if m != photo_data.IPTC_MARK)),
        (photo_data.webp, tuple(m for m in photo_data.MARKERS if m != photo_data.IPTC_MARK)),
        (photo_data.png, (photo_data.SERIAL, photo_data.COMMENT, photo_data.XMP_MARK)),
    ],
    ids=["jpeg", "heic", "webp", "png"],
)
def test_no_metadata_survives(tmp_path, make, markers_expected):
    data = make()
    # The synthetic input really carries the metadata (EXIF serials, GPS, XMP, IPTC, ICC, ...).
    for marker in markers_expected:
        assert marker.encode() in data, marker
    with Image.open(io.BytesIO(data)) as source:
        assert source.getexif().get_ifd(0x8825)  # a GPS IFD
    result = _process(tmp_path, data)
    assert_clean(result.display)
    assert_clean(result.thumb)


def test_capture_time_with_the_cameras_offset(tmp_path):
    result = _process(tmp_path, photo_data.jpeg(taken="2024:05:01 14:30:00", offset="-05:00"))
    assert result.captured == processing.CaptureTime(
        dt.datetime(2024, 5, 1, 14, 30), dt.timedelta(hours=-5)
    )


@pytest.mark.parametrize("bad", ["0000:00:00 00:00:00", "garbage", None])
def test_missing_or_bad_capture_time_is_none(tmp_path, bad):
    assert _process(tmp_path, photo_data.jpeg(taken=bad)).captured is None


def _red_corner(data: bytes) -> str:
    """Which corner holds the red block the synthetic picture has at its top left."""
    with Image.open(io.BytesIO(data)) as img:
        w, h = img.size
        corners = {"tl": (5, 5), "tr": (w - 6, 5), "bl": (5, h - 6), "br": (w - 6, h - 6)}
        red = [
            name for name, xy in corners.items() if img.getpixel(xy)[0] > 200 > img.getpixel(xy)[1]
        ]
    assert len(red) == 1, red
    return red[0]


@pytest.mark.parametrize(
    ("orientation", "size", "corner"),
    [(1, (800, 600), "tl"), (3, (800, 600), "br"), (6, (600, 800), "tr"), (8, (600, 800), "bl")],
)
def test_exif_orientation_is_applied_once(tmp_path, orientation, size, corner):
    for make in (photo_data.jpeg, photo_data.heic):
        result = _process(tmp_path, make(size=(800, 600), orientation=orientation))
        assert (result.width, result.height) == size
        assert _red_corner(result.display) == corner


def test_sizes_display_2048_and_thumb_400(tmp_path):
    result = _process(tmp_path, photo_data.jpeg(size=(4000, 3000)))
    assert (result.width, result.height) == (2048, 1536)
    with Image.open(io.BytesIO(result.thumb)) as thumb:
        assert thumb.size == (400, 300)
    small = _process(tmp_path, photo_data.jpeg(size=(320, 240)))
    assert (small.width, small.height) == (320, 240)  # never enlarged


@pytest.mark.parametrize(
    "data",
    [
        b"SYNTHETIC this is not an image at all\n" * 10,
        b"%PDF-1.4\n%SYNTHETIC\n",
        b"\xff\xd8\xff\xe0 truncated jpeg",
    ],
    ids=["text", "pdf", "truncated"],
)
def test_non_images_are_refused(tmp_path, data):
    with pytest.raises(processing.PhotoError):
        _process(tmp_path, data)


def test_other_image_formats_are_refused(tmp_path):
    buffer = io.BytesIO()
    photo_data.picture((50, 50)).save(buffer, format="GIF")
    with pytest.raises(processing.PhotoError, match="isn't a photo"):
        _process(tmp_path, buffer.getvalue())


def test_pixel_limit(tmp_path):
    png = io.BytesIO()
    photo_data.picture((1000, 1000)).save(png, format="PNG")
    with pytest.raises(processing.PhotoError, match="too many pixels"):
        _process(tmp_path, png.getvalue(), max_pixels=500_000)
    # A JPEG at least twice the display size decodes at a reduced scale (4400x3300 at 1/2,
    # 2200x1650): it fits a limit its header exceeds, but not one its reduced decode exceeds.
    big = photo_data.jpeg(size=(4400, 3300))
    assert _process(tmp_path, big, max_pixels=4_000_000).width == 2048
    with pytest.raises(processing.PhotoError, match="too many pixels"):
        _process(tmp_path, big, max_pixels=3_000_000)


def test_decompression_bomb_is_refused_before_decoding(tmp_path):
    # A tiny PNG whose header claims 30000 x 30000 pixels.
    buffer = io.BytesIO()
    Image.new("1", (30000, 30000)).save(buffer, format="PNG", optimize=True)
    assert len(buffer.getvalue()) < 1_000_000
    with pytest.raises(processing.PhotoError, match="too many pixels"):
        _process(tmp_path, buffer.getvalue())


# --- The trip's zone when the camera wrote no offset -------------------------------------------


def _utc(*args):
    return dt.datetime(*args, tzinfo=dt.UTC)


def test_zone_for_local_picks_where_the_trip_was():
    events = [
        (_utc(2024, 5, 1, 14), "America/Chicago"),  # leaves Chicago 09:00 local
        (_utc(2024, 5, 2, 6), "Europe/Paris"),  # lands in Paris 08:00 local
        (_utc(2024, 5, 9, 9), "Europe/Paris"),
    ]
    assert zones.zone_for_local(events, dt.datetime(2024, 5, 3, 12)) == "Europe/Paris"
    assert zones.zone_for_local(events, dt.datetime(2024, 5, 1, 8)) == "America/Chicago"
    assert zones.zone_for_local(events, dt.datetime(2024, 4, 1, 8)) == "America/Chicago"
    assert zones.zone_for_local([], dt.datetime(2024, 4, 1, 8)) is None


# --- Uploads end to end ------------------------------------------------------------------------


def signed_in(user) -> Client:
    client = Client()
    with as_owner():
        client.force_login(user)
    client.user = user
    return client


@pytest.fixture
def owner(client):
    with as_owner():
        user = user_with_person()
        trip = TripFactory(owner=user, photo_limit_per_contributor=2)
        client.force_login(user)
    client.user, client.trip = user, trip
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
        HTTP_X_CHUNK_SHA256=hashlib.sha256(chunk).hexdigest(),
    )


def upload(client, data: bytes, trip_id=None) -> dict:
    """Upload, complete and process (the worker's job, run here) one photo."""
    trip_id = trip_id or client.trip.pk
    response = start(client, trip_id, len(data))
    assert response.status_code == 201, response.content
    info = response.json()
    for index, offset in enumerate(range(0, len(data), CHUNK)):
        assert send(client, info["id"], index, data[offset : offset + CHUNK]).status_code == 200
    done = client.post(f"{API}/photos/uploads/{info['id']}/complete")
    assert done.status_code == 202, done.content
    assert done.json()["status"] == "processing"
    uploads.process_photo(info["id"], client.user.pk)
    return client.get(f"{API}/photos/uploads/{info['id']}").json()


def test_upload_makes_a_clean_photo_and_discards_the_original(owner, bulk):
    data = photo_data.jpeg(size=(3000, 2000), orientation=6)
    result = upload(owner, data)
    assert result["status"] == "done" and result["error"] == ""
    media = Media.objects.get(pk=result["media_id"])
    assert (media.author_id, media.trip_id, media.source) == (owner.user.pk, owner.trip.pk, "local")
    assert (media.width, media.height) == (1365, 2048)
    # The capture time is kept (in UTC) with the camera's offset.
    assert media.captured_at == _utc(2024, 5, 1, 12, 30)
    assert media.captured_tz == "+02:00"
    # Two files in the trip's folder, and nothing else anywhere under the bulk root.
    files = sorted(p.relative_to(bulk).as_posix() for p in bulk.rglob("*") if p.is_file())
    assert files == [f"media/{media.display_path}", f"media/{media.thumb_path}"]
    assert media.display_path.startswith(f"{owner.trip.pk}/")
    for relative in (media.display_path, media.thumb_path):
        assert_clean((bulk / "media" / relative).read_bytes())
    # The metadata response carries no path.
    rows = owner.get(f"{API}/trips/{owner.trip.pk}/media").json()
    assert rows[0]["captured_tz"] == "+02:00"
    assert "path" not in str(rows) and media.display_path not in str(rows)


def test_capture_time_without_offset_uses_the_trips_zone(owner):
    with as_owner():
        place = Place.objects.create(owner=owner.user, name="Synthetic Hotel", point="POINT(2 48)")
        Stop.objects.create(
            trip=owner.trip,
            place=place,
            kind="lodging",
            author=owner.user,
            arrive_utc=_utc(2024, 5, 1, 8),
            depart_utc=_utc(2024, 5, 4, 8),
            tz="Europe/Paris",
        )
    result = upload(owner, photo_data.heic(taken="2024:05:02 10:00:00", offset=None))
    media = Media.objects.get(pk=result["media_id"])
    assert media.captured_tz == "Europe/Paris"
    assert media.captured_at == _utc(2024, 5, 2, 8)


def test_capture_time_without_offset_or_trip_zone(owner):
    result = upload(owner, photo_data.heic(taken="2024:05:02 10:00:00", offset=None))
    media = Media.objects.get(pk=result["media_id"])
    assert (media.captured_at, media.captured_tz) == (_utc(2024, 5, 2, 10), "")


def test_a_non_image_fails_clearly_and_leaves_nothing(owner, bulk):
    result = upload(owner, b"SYNTHETIC not a photo\n" * 100)
    assert result["status"] == "failed"
    assert "isn't a photo" in result["error"]
    assert not Media.objects.exists()
    assert [p for p in bulk.rglob("*") if p.is_file()] == []


def test_size_limit(owner, settings):
    settings.TRAVEL_PHOTO_MAX_BYTES = 10_000
    assert start(owner, owner.trip.pk, 10_001).status_code == 413
    assert start(owner, owner.trip.pk, 0).status_code == 422
    assert start(owner, owner.trip.pk, 10_000).status_code == 201


def test_per_contributor_limit_counts_pending_uploads(owner):
    small = photo_data.jpeg(size=(64, 48))
    upload(owner, small)
    pending = start(owner, owner.trip.pk, 100)
    assert pending.status_code == 201
    third = start(owner, owner.trip.pk, 100)
    assert third.status_code == 409 and "(2)" in third.json()["detail"]
    owner.delete(f"{API}/photos/uploads/{pending.json()['id']}")
    assert start(owner, owner.trip.pk, 100).status_code == 201
    # The limit is per contributor: a participant has their own.
    with as_owner():
        bob = user_with_person()
        ParticipantFactory(trip=owner.trip, person=bob.person)
    assert start(signed_in(bob), owner.trip.pk, 100).status_code == 201


def test_limit_backstop_fails_the_upload(owner):
    """Two uploads both started under the limit; the trigger refuses the one past it."""
    with as_owner():
        Trip.objects.filter(pk=owner.trip.pk).update(photo_limit_per_contributor=1)
        owner.trip.refresh_from_db()
    with rls_context(owner.user.pk):
        first = uploads.create_session(
            owner.user.pk, owner.trip.pk, owner.trip.photo_limit_per_contributor, 10
        )
        PhotoUpload.objects.filter(pk=first.pk).update(status="aborted")  # slip past the count
        second = uploads.create_session(
            owner.user.pk, owner.trip.pk, owner.trip.photo_limit_per_contributor, 10
        )
        PhotoUpload.objects.update(status="processing")
    data = photo_data.jpeg(size=(64, 48))
    for session in (first, second):
        uploads.part_path(session).write_bytes(data)
        uploads.process_photo(str(session.pk), owner.user.pk)
    with as_owner():
        states = {
            pk: (status, error)
            for pk, status, error in PhotoUpload.objects.values_list("pk", "status", "error")
        }
        assert Media.objects.count() == 1
    assert states[first.pk][0] == "done"
    assert states[second.pk] == ("failed", "you have added as many photos as this trip allows")


def test_chunks_resume_and_checksums(owner):
    data = photo_data.jpeg(size=(400, 300))
    info = start(owner, owner.trip.pk, len(data)).json()
    first = data[:CHUNK]
    assert send(owner, info["id"], 0, first).status_code == 200
    assert send(owner, info["id"], 0, first).status_code == 200  # a retried chunk
    assert send(owner, info["id"], 2, data[CHUNK : 2 * CHUNK]).status_code == 409
    bad = owner.put(
        f"{API}/photos/uploads/{info['id']}/chunks/1",
        data[CHUNK : 2 * CHUNK],
        content_type="application/octet-stream",
        HTTP_X_CHUNK_SHA256="0" * 64,
    )
    assert bad.status_code == 422
    assert owner.post(f"{API}/photos/uploads/{info['id']}/complete").status_code == 409


def test_someone_elses_upload_is_not_found(owner):
    info = start(owner, owner.trip.pk, 100).json()
    with as_owner():
        other = user_with_person()
    client = signed_in(other)
    assert client.get(f"{API}/photos/uploads/{info['id']}").status_code == 404
    assert send(client, info["id"], 0, b"x" * 100).status_code == 404
    assert client.post(f"{API}/photos/uploads/{info['id']}/complete").status_code == 404
    assert client.delete(f"{API}/photos/uploads/{info['id']}").status_code == 404


def test_complete_queues_one_job_with_the_processing_lock(owner):
    from django.db import connection

    data = photo_data.jpeg(size=(64, 48))
    info = start(owner, owner.trip.pk, len(data)).json()
    send(owner, info["id"], 0, data)
    owner.post(f"{API}/photos/uploads/{info['id']}/complete")
    with connection.cursor() as cursor:
        cursor.execute("SELECT task_name, lock FROM procrastinate_jobs")
        assert cursor.fetchall() == [("media.process_photo", "photo-processing")]


# --- Serving -----------------------------------------------------------------------------------


def test_serving_headers(owner):
    media_id = upload(owner, photo_data.jpeg(size=(900, 600)))["media_id"]
    for which, edge in (("display", 900), ("thumb", 400)):
        response = owner.get(f"{API}/media/{media_id}/{which}")
        assert response.status_code == 200
        assert response["Content-Type"] == "image/webp"
        # Kept by the API's `private, no-store` default (M-8, D-410).
        assert response["Cache-Control"] == "private, max-age=3600"
        assert response["X-Content-Type-Options"] == "nosniff"
        assert response["X-Frame-Options"] == "DENY"
        assert "Content-Security-Policy" in response
        body = b"".join(response.streaming_content)
        assert_clean(body)
        with Image.open(io.BytesIO(body)) as img:
            assert max(img.size) == edge


def test_serving_a_missing_file_is_404(owner, bulk):
    media_id = upload(owner, photo_data.jpeg(size=(64, 48)))["media_id"]
    media = Media.objects.get(pk=media_id)
    (bulk / "media" / media.thumb_path).unlink()
    assert owner.get(f"{API}/media/{media_id}/thumb").status_code == 404
    assert owner.get(f"{API}/media/{media_id}/display").status_code == 200


def test_paths_cannot_leave_the_media_root(bulk):
    (bulk / "secret").write_bytes(b"SYNTHETIC")
    assert store.resolve("../secret") is None
    assert store.resolve("/etc/passwd") is None
    assert store.resolve("") is None
    assert store.resolve("1/a-display.webp") == (bulk / "media" / "1" / "a-display.webp").resolve()


# --- Cover -------------------------------------------------------------------------------------


def test_owner_chooses_any_photo_as_cover_and_it_shows_in_the_list(owner):
    mine = upload(owner, photo_data.jpeg(size=(64, 48)))["media_id"]
    with as_owner():
        bob = user_with_person()
        ParticipantFactory(trip=owner.trip, person=bob.person)
    client = signed_in(bob)
    client.trip = owner.trip
    bobs = upload(client, photo_data.jpeg(size=(64, 48)))["media_id"]
    # Bob may not choose, not even his own photo.
    assert (
        client.put(
            f"{API}/trips/{owner.trip.pk}/cover",
            {"media_id": bobs},
            content_type="application/json",
        ).status_code
        == 403
    )
    for media_id in (mine, bobs, None):
        response = owner.put(
            f"{API}/trips/{owner.trip.pk}/cover",
            {"media_id": media_id},
            content_type="application/json",
        )
        assert response.status_code == 200 and response.json() == {"cover_media_id": media_id}
        listed = owner.get(f"{API}/trips").json()["items"]
        assert [t["cover_media_id"] for t in listed if t["id"] == owner.trip.pk] == [media_id]


def test_cover_must_be_a_photo_of_the_trip(owner):
    with as_owner():
        other_trip = TripFactory(owner=owner.user)
    media_id = upload(owner, photo_data.jpeg(size=(64, 48)), trip_id=other_trip.pk)["media_id"]
    response = owner.put(
        f"{API}/trips/{owner.trip.pk}/cover",
        {"media_id": media_id},
        content_type="application/json",
    )
    assert response.status_code == 422


def test_deleting_the_cover_photo_clears_the_cover_and_its_files(
    owner, bulk, django_capture_on_commit_callbacks
):
    media_id = upload(owner, photo_data.jpeg(size=(64, 48)))["media_id"]
    owner.put(
        f"{API}/trips/{owner.trip.pk}/cover",
        {"media_id": media_id},
        content_type="application/json",
    )
    with django_capture_on_commit_callbacks(execute=True):
        assert owner.delete(f"{API}/media/{media_id}").status_code == 204
    assert [p for p in bulk.rglob("*") if p.is_file()] == []
    assert owner.get(f"{API}/trips/{owner.trip.pk}").json()["cover_media_id"] is None


def test_deleting_the_trip_deletes_its_photo_folder(
    owner, bulk, django_capture_on_commit_callbacks
):
    upload(owner, photo_data.jpeg(size=(64, 48)))
    assert store.trip_dir(owner.trip.pk).is_dir()
    with django_capture_on_commit_callbacks(execute=True):
        assert owner.delete(f"{API}/trips/{owner.trip.pk}").status_code == 204
    assert not store.trip_dir(owner.trip.pk).exists()


def test_a_rolled_back_delete_keeps_the_files(owner, bulk, django_capture_on_commit_callbacks):
    media_id = upload(owner, photo_data.jpeg(size=(64, 48)))["media_id"]
    from django.db import transaction

    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        try:
            with transaction.atomic():
                with rls_context(owner.user.pk):
                    Media.objects.filter(pk=media_id).delete()
                raise RuntimeError
        except RuntimeError:
            pass
    assert callbacks == []
    assert len([p for p in bulk.rglob("*") if p.is_file()]) == 2


# --- The sweep ---------------------------------------------------------------------------------


def _age(path, hours=2):
    old = time.time() - hours * 3600
    os.utime(path, (old, old))


def test_sweep_deletes_unreferenced_files_and_reports_missing_ones(owner, bulk, caplog):
    kept = Media.objects.get(pk=upload(owner, photo_data.jpeg(size=(64, 48)))["media_id"])
    gone = Media.objects.get(pk=upload(owner, photo_data.jpeg(size=(64, 48)))["media_id"])
    folder = store.trip_dir(owner.trip.pk)
    orphan, fresh = folder / ("ab" * 16 + "-display.webp"), folder / ("cd" * 16 + "-thumb.webp")
    orphan.write_bytes(b"SYNTHETIC")
    fresh.write_bytes(b"SYNTHETIC")
    _age(orphan)
    for relative in (kept.display_path, kept.thumb_path):
        _age(bulk / "media" / relative, hours=100)  # old but referenced: never touched
    (bulk / "media" / gone.thumb_path).unlink()
    with rls_context(owner.user.pk):
        summary = sweep.sweep_owner(owner.user.pk)
    assert summary == {
        "orphan_files_deleted": 1,
        "rows_missing_files": 1,
        "stalled_uploads": 0,
        "trips_skipped": 0,
    }
    assert not orphan.exists() and fresh.exists()
    assert (bulk / "media" / kept.display_path).exists()
    assert (bulk / "media" / kept.thumb_path).exists()
    assert (bulk / "media" / gone.display_path).exists()  # the row still references it
    assert Media.objects.filter(pk=gone.pk).exists()  # reported, not deleted
    assert f"photo {gone.pk} has a missing file" in caplog.text


@pytest.mark.django_db(databases=["default", "ratelimit"])
def test_sweep_leaves_a_trip_alone_while_a_merge_into_it_is_in_flight(owner, bulk, monkeypatch):
    """Delta review M-2: a merge or join links photos into the survivor's folder (keeping their
    old mtime) before it commits the rows that reference them. The sweep must not take those
    files for orphans: while a merge holds the trip's lock, the sweep skips that trip."""
    from django.db import connections

    from travel.trips import merge

    folder = store.trip_dir(owner.trip.pk)
    folder.mkdir(parents=True, exist_ok=True)
    adopted = folder / ("ab" * 16 + "-display.webp")
    adopted.write_bytes(b"SYNTHETIC")
    _age(adopted)
    other = connections["ratelimit"]  # a second session, as the merging request would be
    monkeypatch.setattr(merge, "connection", other)
    with other.cursor() as cursor:
        cursor.execute("BEGIN")
        try:
            merge._lock(owner.trip.pk)  # the merge's own lock, held until it commits
            with rls_context(owner.user.pk):
                summary = sweep.sweep_owner(owner.user.pk)
        finally:
            cursor.execute("ROLLBACK")
    assert summary["orphan_files_deleted"] == 0 and summary["trips_skipped"] == 1
    assert adopted.exists()
    with rls_context(owner.user.pk):  # no merge any more: a real orphan goes
        assert sweep.sweep_owner(owner.user.pk)["orphan_files_deleted"] == 1
    assert not adopted.exists()


def test_sweep_only_looks_at_the_users_own_trips(owner, bulk):
    with as_owner():
        other_trip = TripFactory()
    folder = store.trip_dir(other_trip.pk)
    folder.mkdir(parents=True)
    stray = folder / ("ef" * 16 + "-display.webp")
    stray.write_bytes(b"SYNTHETIC")
    _age(stray)
    with rls_context(owner.user.pk):
        sweep.sweep_owner(owner.user.pk)
    assert stray.exists()


def test_sweep_fails_stalled_uploads_and_forgets_old_ones(owner):
    from django.utils import timezone

    info = start(owner, owner.trip.pk, 100).json()
    old = timezone.now() - dt.timedelta(days=3)
    with as_owner():
        PhotoUpload.objects.filter(pk=info["id"]).update(updated_at=old)
        done = PhotoUpload.objects.create(
            owner=owner.user, trip=owner.trip, total_size=1, chunk_size=1, status="done"
        )
        PhotoUpload.objects.filter(pk=done.pk).update(updated_at=old)
    part = uploads.part_path(PhotoUpload.objects.get(pk=info["id"]))
    assert part.exists()
    with rls_context(owner.user.pk):
        summary = sweep.sweep_owner(owner.user.pk)
    assert summary["stalled_uploads"] == 1
    assert not part.exists()
    stalled = PhotoUpload.objects.get(pk=info["id"])
    assert stalled.status == "failed" and "stalled" in stalled.error
    assert not PhotoUpload.objects.filter(pk=done.pk).exists()


def test_photo_sweep_is_a_scheduled_user_job():
    job = jobs.REGISTRY["photo_sweep"]
    assert job.scheduled and job.body == "travel.media.sweep.sweep_owner"
    assert job.cron == "29 3 * * *"


def test_a_chunk_for_an_upload_whose_part_file_is_gone(owner):
    info = start(owner, owner.trip.pk, 100).json()
    with rls_context(owner.user.pk):
        uploads.part_path(PhotoUpload.objects.get(pk=info["id"])).unlink()
    assert send(owner, info["id"], 0, b"x" * 100).status_code == 410


def test_a_store_failure_fails_the_upload(owner, monkeypatch):
    def full(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(store, "write_photo", full)
    result = upload(owner, photo_data.jpeg(size=(64, 48)))
    assert result["status"] == "failed" and "couldn't be stored" in result["error"]
