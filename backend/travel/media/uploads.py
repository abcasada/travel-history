"""Basic photo uploads (photos.md §16.1, D-220).

The chunk protocol is the import uploads' (D-33: in-order chunks with their SHA-256, a retried
last chunk is harmless); the session is a `PhotoUpload` on one trip. On completion the worker
(`process_photo`) re-encodes the file into two clean WebP renditions, records a `Media` row as
the uploader, and deletes the original: nothing of it is kept (CLAUDE.md rule 8).

Limits: one upload at most `TRAVEL_PHOTO_MAX_BYTES`; a contributor's photos on a trip, counting
uploads still on their way, at most the trip's `photo_limit_per_contributor` (the media trigger
is the backstop); decoding is bounded by `TRAVEL_PHOTO_MAX_PIXELS` (processing.py).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import logging
from typing import BinaryIO

from django.conf import settings
from django.db import DatabaseError, IntegrityError, connection
from django.utils import timezone

from travel.accounts.models import UploadToken
from travel.core.rls import rls_context
from travel.history import uploads as history_uploads

from . import processing, store, zones
from .models import Media, PhotoUpload

log = logging.getLogger(__name__)

STALE_AFTER = dt.timedelta(days=1)  # an open or processing upload nobody finished
KEEP_FINISHED = dt.timedelta(days=2)  # done/failed/aborted rows, for the uploader's status poll
ACTIVE = (PhotoUpload.Status.OPEN, PhotoUpload.Status.PROCESSING)

UploadError = history_uploads.UploadError


def part_path(session: PhotoUpload):
    return store.parts_dir(session.owner_id) / f"{session.pk}.part"


def photos_used(owner_id: int, trip_id: int) -> int:
    """The contributor's basic photos on the trip plus their uploads still on their way."""
    stored = Media.objects.filter(
        trip_id=trip_id, author_id=owner_id, source=Media.Source.LOCAL
    ).count()
    pending = PhotoUpload.objects.filter(
        trip_id=trip_id, owner_id=owner_id, status__in=ACTIVE
    ).count()
    return stored + pending


def token_photo_limit(trip_id: int) -> int | None:
    """The trip's photo limit per contributor, for the companion's upload token (which can't
    read the trip, trips 0017, D-410): NULL unless the token is live, may upload photos and its
    account may add photos to the trip."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT app.upload_token_photo_limit(%s)", [trip_id])
        return cursor.fetchone()[0]


def create_session(
    owner_id: int,
    trip_id: int,
    photo_limit: int,
    size: int,
    *,
    origin: str = PhotoUpload.Origin.SESSION,
    upload_token: UploadToken | None = None,
) -> PhotoUpload:
    """The caller has checked that the owner may add photos to the trip. With the companion's
    upload token (D-290) the counts below see only that token's uploads in progress; the media
    trigger still holds the trip's limit when the photos are recorded."""
    if size <= 0:
        raise UploadError(422, "empty file")
    if size > settings.TRAVEL_PHOTO_MAX_BYTES:
        mib = settings.TRAVEL_PHOTO_MAX_BYTES // (1024 * 1024)
        raise UploadError(413, f"photos can be at most {mib} MB")
    drop_stale(owner_id)
    limit = photo_limit
    if photos_used(owner_id, trip_id) >= limit:
        raise UploadError(409, f"you have added as many photos as this trip allows ({limit})")
    session = PhotoUpload.objects.create(
        owner_id=owner_id,
        trip_id=trip_id,
        total_size=size,
        chunk_size=settings.TRAVEL_UPLOAD_CHUNK_BYTES,
        origin=origin,
        upload_token=upload_token,
    )
    path = part_path(session)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600)
    return session


def receive_chunk(
    session: PhotoUpload, index: int, stream: BinaryIO, length: int, sha256: str
) -> PhotoUpload:
    path = part_path(session)
    if session.status == PhotoUpload.Status.OPEN and not path.is_file():
        raise UploadError(410, "this upload is gone; add the photo again")
    # PhotoUpload is duck-typed as the import upload session (same fields), hence the ignores.
    return history_uploads.receive_chunk(  # type: ignore[return-value]
        session,  # type: ignore[arg-type]
        index,
        stream,
        length,
        sha256,
        path=path,
    )


def complete(session: PhotoUpload) -> PhotoUpload:
    """Close the upload and queue the worker job (enqueued in the same transaction)."""
    from .tasks import process_photo

    if session.status != PhotoUpload.Status.OPEN:
        raise UploadError(409, "upload is not open")
    if session.received_bytes != session.total_size:
        raise UploadError(409, "upload is incomplete")
    session.status = PhotoUpload.Status.PROCESSING
    session.save(update_fields=["status", "updated_at"])
    # One photo decodes at a time across the worker: that bounds its memory (D-220).
    process_photo.configure(lock="photo-processing").defer(
        upload_id=str(session.pk), owner_id=session.owner_id
    )
    return session


def abort(session: PhotoUpload) -> None:
    session.status = PhotoUpload.Status.ABORTED
    session.save(update_fields=["status", "updated_at"])
    part_path(session).unlink(missing_ok=True)


REVOKED = "the upload device was revoked"


def stop_token_uploads(token: UploadToken) -> int:
    """A revoked token's uploads end at once (D-290): those still receiving chunks are aborted,
    those waiting for the worker fail (the job then finds nothing to do). Runs as the token's
    owner; row-level security refuses to finish them anyway once the token is revoked."""
    stopped = 0
    for session in PhotoUpload.objects.filter(upload_token=token, status__in=ACTIVE):
        if session.status == PhotoUpload.Status.OPEN:
            abort(session)
        else:
            _fail(session, REVOKED)
            part_path(session).unlink(missing_ok=True)
        stopped += 1
    return stopped


def _fail(session: PhotoUpload, message: str) -> None:
    session.status = PhotoUpload.Status.FAILED
    session.error = message[:200]
    session.save(update_fields=["status", "error", "updated_at"])


def drop_stale(owner_id: int) -> int:
    """Fail the owner's uploads that stalled (no chunk, or a lost worker job, for a day), delete
    their part files, and forget finished uploads after two days. Runs as the owner."""
    now = timezone.now()
    stale = list(
        PhotoUpload.objects.filter(
            owner_id=owner_id, status__in=ACTIVE, updated_at__lt=now - STALE_AFTER
        )
    )
    for session in stale:
        _fail(session, "the upload stalled; add the photo again")
        part_path(session).unlink(missing_ok=True)
    PhotoUpload.objects.filter(owner_id=owner_id, updated_at__lt=now - KEEP_FINISHED).exclude(
        status__in=ACTIVE
    ).delete()
    return len(stale)


def process_photo(upload_id: str, owner_id: int) -> PhotoUpload:
    """Worker job: re-encode, store the renditions, record the photo, delete the original.
    The database work runs as the uploader under RLS, in short transactions."""
    with rls_context(owner_id):
        session = PhotoUpload.objects.get(pk=upload_id)
    if session.status != PhotoUpload.Status.PROCESSING:
        return session  # a retried job after the work was done
    part = part_path(session)
    try:
        result = processing.process(part, settings.TRAVEL_PHOTO_MAX_PIXELS)
    except processing.PhotoError as error:
        with rls_context(owner_id):
            _fail(session, str(error))
        part.unlink(missing_ok=True)
        return session
    except Exception as error:  # noqa: BLE001 (any decoder failure fails this upload only)
        log.warning("photo upload %s failed: %s", session.pk, type(error).__name__)
        with rls_context(owner_id):
            _fail(session, "this photo couldn't be processed")
        part.unlink(missing_ok=True)
        return session
    part.unlink(missing_ok=True)  # the original is not kept (rule 8)

    try:
        display_path, thumb_path = store.write_photo(
            session.trip_id, session.pk.hex, result.display, result.thumb
        )
    except OSError as error:  # a full or failing disk; the sweep removes any half-written file
        log.warning("photo upload %s not stored: %s", session.pk, type(error).__name__)
        with rls_context(owner_id):
            _fail(session, "the photo couldn't be stored; try again later")
        return session
    try:
        with rls_context(owner_id):
            captured_at, captured_tz = _capture(session.trip_id, result.captured)
            media = Media.objects.create(
                trip_id=session.trip_id,
                author_id=owner_id,
                source=Media.Source.LOCAL,
                display_path=display_path,
                thumb_path=thumb_path,
                width=result.width,
                height=result.height,
                bytes=len(result.display) + len(result.thumb),
                sha256=hashlib.sha256(result.display).hexdigest(),
                captured_at=captured_at,
                captured_tz=captured_tz,
            )
            session.status, session.media = PhotoUpload.Status.DONE, media
            session.save(update_fields=["status", "media", "updated_at"])
    except (IntegrityError, DatabaseError) as error:
        store.delete_files(display_path, thumb_path)
        state = getattr(error.__cause__, "sqlstate", "")
        with rls_context(owner_id):
            session.refresh_from_db()
            if state == "23514":  # the per-contributor limit trigger
                _fail(session, "you have added as many photos as this trip allows")
            elif state == "42501":  # RLS: no longer allowed to add photos to the trip
                _fail(session, REVOKED if _token_revoked(session) else NO_LONGER)
            else:
                raise
    return session


NO_LONGER = "you can no longer add photos to this trip"


def _token_revoked(session: PhotoUpload) -> bool:
    """The companion's token was revoked while the worker had its photo (D-290)."""
    if session.upload_token_id is None:
        return False
    return UploadToken.objects.filter(pk=session.upload_token_id, revoked_at__isnull=False).exists()


def _capture(
    trip_id: int, captured: processing.CaptureTime | None
) -> tuple[dt.datetime | None, str]:
    """(UTC time, zone) for the row: the camera's offset if it wrote one ("+02:00"), else the
    trip's zone at that time (an IANA name), else the wall-clock time read as UTC with no zone."""
    if captured is None:
        return None, ""
    if captured.offset is not None:
        zone = dt.timezone(captured.offset)
        minutes = int(captured.offset.total_seconds()) // 60
        sign = "-" if minutes < 0 else "+"
        label = f"{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"
        return captured.local.replace(tzinfo=zone).astimezone(dt.UTC), label
    name = zones.zone_for_local(zones.trip_events(trip_id), captured.local)
    if name is None:
        return captured.local.replace(tzinfo=dt.UTC), ""
    return captured.local.replace(tzinfo=zones.ZoneInfo(name)).astimezone(dt.UTC), name
