"""Resumable chunked uploads (PLAN.md §17, D-33). Chunks arrive in order, each with its SHA-256;
re-sending the last chunk is harmless, so clients can retry after any network failure. The
finished file is stored and imported by the worker (`process_upload`), never in the request."""

from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path
from typing import BinaryIO

from django.conf import settings
from django.db import connection
from django.db.models import Sum
from django.utils import timezone

from travel.accounts.models import UploadToken
from travel.core.rls import rls_context

from . import importers, rawstore
from .models import ImportBatch, RawFile, UploadSession

STALE_AFTER = dt.timedelta(days=7)
# Kinds with a tighter limit than TRAVEL_UPLOAD_MAX_BYTES. A trip spreadsheet is hand-typed;
# anything bigger is a mistake or a zip bomb (§28.1).
KIND_MAX_BYTES: dict[str, int] = {ImportBatch.Kind.TRIP_SHEET: 10 * 1024 * 1024}
# What the companion's upload token may import (item 44c, D-430): location history, which needs
# no review step in the browser. Trip spreadsheets stop at a preview, and flight files are
# imported from the browser.
TOKEN_KINDS = importers.POINT_KINDS
REVOKED = "the upload device was revoked before the import started"


class UploadError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def part_path(session: UploadSession) -> Path:
    return Path(settings.BULK_DIR) / "uploads" / str(session.owner_id) / f"{session.pk}.part"


def _bytes_in_use(owner_id: int) -> int:
    """The owner's archived raw files plus their uploads still open, against the quota."""
    stored = RawFile.objects.filter(owner_id=owner_id).aggregate(n=Sum("compressed_size"))["n"]
    pending = UploadSession.objects.filter(
        owner_id=owner_id, status=UploadSession.Status.OPEN
    ).aggregate(n=Sum("total_size"))["n"]
    return (stored or 0) + (pending or 0)


def _token_bytes_in_use() -> int | None:
    """`_bytes_in_use` for the companion's upload token, which reads no raw file and only its own
    uploads (history 0017): one number from `app.upload_token_import_bytes()`, NULL unless the
    token is live and has the `imports` scope."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT app.upload_token_import_bytes()")
        return cursor.fetchone()[0]


def drop_stale_sessions(owner_id: int) -> int:
    """Abort the owner's uploads that got no chunk for `STALE_AFTER` and delete their part
    files. Runs when the owner starts a new upload and nightly for everyone (job
    `stale_uploads`, travel/core/jobs.py), always as the owner under RLS."""
    cutoff = timezone.now() - STALE_AFTER
    stale = list(
        UploadSession.objects.filter(
            owner_id=owner_id, status=UploadSession.Status.OPEN, updated_at__lt=cutoff
        )
    )
    for session in stale:
        abort(session)
    return len(stale)


def create_session(
    owner_id: int,
    *,
    filename: str,
    size: int,
    kind: str,
    content_type: str = "",
    uploaded_via: str = RawFile.UploadedVia.WEB,
    upload_token: UploadToken | None = None,
) -> UploadSession:
    """With the companion's upload token (D-430) the session records it, and the stale sweep
    below sees only that token's uploads (the nightly job sweeps the rest)."""
    if kind not in ImportBatch.Kind.values:
        raise UploadError(422, "unknown import kind")
    if upload_token is not None and kind not in TOKEN_KINDS:
        raise UploadError(422, "the companion uploads only Timeline and GPX files")
    if size <= 0:
        raise UploadError(422, "empty file")
    if size > min(settings.TRAVEL_UPLOAD_MAX_BYTES, KIND_MAX_BYTES.get(kind, size)):
        raise UploadError(413, "file is larger than the upload limit")
    drop_stale_sessions(owner_id)
    in_use = _bytes_in_use(owner_id) if upload_token is None else _token_bytes_in_use()
    if in_use is None:
        raise UploadError(403, "this device can't upload location history")
    if in_use + size > settings.TRAVEL_USER_QUOTA_BYTES:
        raise UploadError(413, "storage quota exceeded")
    if upload_token is not None:
        uploaded_via = RawFile.UploadedVia.COMPANION
    session = UploadSession.objects.create(
        owner_id=owner_id,
        filename=Path(filename).name[:255] or "upload",
        content_type=content_type[:100],
        kind=kind,
        total_size=size,
        chunk_size=settings.TRAVEL_UPLOAD_CHUNK_BYTES,
        uploaded_via=uploaded_via,
        upload_token=upload_token,
    )
    path = part_path(session)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600)
    return session


def receive_chunk(
    session: UploadSession,
    index: int,
    stream: BinaryIO,
    length: int,
    sha256: str,
    path: Path | None = None,
) -> UploadSession:
    """Append one chunk. Photo uploads (`travel.media.uploads`, D-220) pass their own session
    row, with the same fields, and their part file's `path`."""
    if session.status != UploadSession.Status.OPEN:
        raise UploadError(409, "upload is not open")
    sha256 = sha256.strip().lower()
    if index == session.next_index - 1 and sha256 == session.last_chunk_sha256:
        return session  # a retried chunk we already have
    if index != session.next_index:
        raise UploadError(409, f"expected chunk {session.next_index}")
    if length <= 0 or length > session.chunk_size:
        raise UploadError(413, "chunk too large")
    if session.received_bytes + length > session.total_size:
        raise UploadError(413, "more data than the declared size")
    last = session.received_bytes + length == session.total_size
    if not last and length != session.chunk_size:
        raise UploadError(422, "only the last chunk may be shorter than chunk_size")
    data = stream.read(length + 1)
    if len(data) != length:
        raise UploadError(422, "chunk length does not match Content-Length")
    if hashlib.sha256(data).hexdigest() != sha256:
        raise UploadError(422, "chunk checksum mismatch")
    with (path or part_path(session)).open("r+b") as handle:
        # Write at the recorded offset (a crash mid-append must not leave stray bytes).
        handle.seek(session.received_bytes)
        handle.write(data)
        handle.truncate()
    session.received_bytes += length
    session.next_index += 1
    session.last_chunk_sha256 = sha256
    session.save(update_fields=["received_bytes", "next_index", "last_chunk_sha256", "updated_at"])
    return session


def complete(session: UploadSession) -> ImportBatch:
    """Close the upload and queue the worker job (enqueued in the same transaction)."""
    from .tasks import process_upload

    if session.status != UploadSession.Status.OPEN:
        raise UploadError(409, "upload is not open")
    if session.received_bytes != session.total_size:
        raise UploadError(409, "upload is incomplete")
    batch = ImportBatch.objects.create(
        owner_id=session.owner_id, kind=session.kind, upload_token_id=session.upload_token_id
    )
    session.status = UploadSession.Status.COMPLETE
    session.import_batch = batch
    session.save(update_fields=["status", "import_batch", "updated_at"])
    process_upload.configure(lock=f"imports-user-{session.owner_id}").defer(
        upload_id=str(session.pk), owner_id=session.owner_id
    )
    return batch


def abort(session: UploadSession) -> None:
    session.status = UploadSession.Status.ABORTED
    session.save(update_fields=["status", "updated_at"])
    part_path(session).unlink(missing_ok=True)


def stop_token_imports(token: UploadToken) -> int:
    """A revoked token's import uploads end (D-430, as its photos', D-290): those still
    receiving chunks are aborted, and batches not yet started fail (the worker job then finds
    nothing to do). An import already running finishes: its bytes all arrived while the token
    was live. Runs as the token's owner; row-level security refuses to complete a revoked
    token's upload anyway."""
    stopped = 0
    for session in UploadSession.objects.filter(
        upload_token=token, status=UploadSession.Status.OPEN
    ):
        abort(session)
        stopped += 1
    stopped += ImportBatch.objects.filter(
        upload_token=token, status=ImportBatch.Status.QUEUED
    ).update(status=ImportBatch.Status.FAILED, error=REVOKED, finished_at=timezone.now())
    return stopped


def _revoked_before_start(batch: ImportBatch) -> bool:
    """A token's batch that hadn't started when the token was revoked: failed, never run. One
    already running (a retried job) goes on."""
    if batch.upload_token_id is None:
        return False
    if batch.status == ImportBatch.Status.FAILED:
        return batch.error == REVOKED
    if batch.status != ImportBatch.Status.QUEUED:
        return False
    if not UploadToken.objects.filter(pk=batch.upload_token_id, revoked_at__isnull=False).exists():
        return False
    batch.status, batch.error = ImportBatch.Status.FAILED, REVOKED
    batch.finished_at = timezone.now()
    batch.save(update_fields=["status", "error", "finished_at"])
    return True


def reparse_identical(batch: ImportBatch, raw: RawFile) -> bool:
    """A trip spreadsheet's outcome depends on the trips as they are now, so identical bytes are
    parsed again into a new preview, unless a preview of them is still open: then that one is
    shown again (the duplicate status points at it; §28.8, D-100)."""
    if batch.kind != ImportBatch.Kind.TRIP_SHEET:
        return False
    return (
        not ImportBatch.objects.filter(
            raw_file=raw, kind=batch.kind, status=ImportBatch.Status.PREVIEW
        )
        .exclude(pk=batch.pk)
        .exists()
    )


def process_upload(upload_id: str, owner_id: int) -> ImportBatch:
    """Worker job: checksum, detect identical re-uploads, archive the raw file, run the importer.
    Each step runs in its own short transaction as the owner."""
    with rls_context(owner_id):
        session = UploadSession.objects.get(pk=upload_id)
        batch = session.import_batch
        assert batch is not None  # set when the session is created
        if _revoked_before_start(batch):
            # Never archived: the part file goes (rule 12 covers raw files, not these bytes).
            part_path(session).unlink(missing_ok=True)
            return batch
        batch.status, batch.started_at = ImportBatch.Status.PROCESSING, timezone.now()
        batch.save(update_fields=["status", "started_at"])
    if batch.raw_file_id is None:  # not yet archived (a retried job skips straight to import)
        part = part_path(session)
        digest = rawstore.sha256_file(part)
        with rls_context(owner_id):
            existing = rawstore.find_existing(owner_id, digest)
            if existing is not None and reparse_identical(batch, existing):
                batch.raw_file = existing
                batch.save(update_fields=["raw_file"])
                part.unlink(missing_ok=True)
                return importers.run(batch.pk, owner_id)
            if existing is not None:
                earlier = ImportBatch.objects.filter(raw_file=existing).exclude(pk=batch.pk)
                if batch.kind == ImportBatch.Kind.TRIP_SHEET:
                    earlier = earlier.filter(status=ImportBatch.Status.PREVIEW)
                first = earlier.order_by("created_at").first()
                batch.raw_file = existing
                batch.status = ImportBatch.Status.DUPLICATE
                batch.summary = {"duplicate_of_batch": first.pk if first else None}
                batch.finished_at = timezone.now()
                batch.save(update_fields=["raw_file", "status", "summary", "finished_at"])
                part.unlink(missing_ok=True)
                return batch
            raw = rawstore.store_file(
                owner_id,
                part,
                original_name=session.filename,
                content_type=session.content_type,
                uploaded_via=session.uploaded_via,
                sha256=digest,
            )
            batch.raw_file = raw
            batch.save(update_fields=["raw_file"])
        part.unlink(missing_ok=True)
    return importers.run(batch.pk, owner_id)
