"""Basic photo endpoints (photos.md §16.1, api.md §17, D-220): uploads, the image files, the
trip cover. Photo metadata (list, caption, delete) stays with the trip's other contributions in
travel.trips.api.

The image files are served only here, through the trip's visibility (RLS and the policy), with
`Cache-Control: private`; there is no static path to them and nothing public until T37.

The five upload endpoints also take the companion app's upload token (D-290,
docs/companion-upload.md): with it they reach only that token's own uploads, on trips its account
may add photos to. Every other endpoint refuses the token.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Literal

from django.http import FileResponse, HttpRequest
from django.utils import timezone
from ninja import Router, Schema, Status
from ninja.errors import HttpError

from travel.core import policy
from travel.core.api_auth import UPLOAD_AUTH
from travel.trips.models import Trip
from travel.trips.services import TripError, guarded_write

from . import store, uploads
from .models import Media, PhotoUpload

router = Router(tags=["photos"])

# A photo's files never change (a new photo is a new file name), so the browser may keep them a
# while; `private` keeps every shared cache out.
CACHE_CONTROL = "private, max-age=3600"


class PhotoUploadIn(Schema):
    size: int


class PhotoUploadOut(Schema):
    id: uuid.UUID
    trip_id: int
    total_size: int
    chunk_size: int
    received_bytes: int
    next_index: int
    status: str
    error: str
    media_id: int | None
    created_at: dt.datetime


class CoverIn(Schema):
    media_id: int | None


class CoverOut(Schema):
    cover_media_id: int | None


def _trip(request: HttpRequest, trip_id: int) -> Trip:
    trip = policy.visible_trips(request.user).filter(pk=trip_id).first()
    if trip is None or not policy.can_view_trip(request.user, trip):
        raise HttpError(404, "trip not found")
    return trip


def _photo_trip(request: HttpRequest, trip_id: int) -> tuple[int, int]:
    """The trip a new upload goes to and its photo limit per contributor, if the caller may add
    photos to it."""
    token = getattr(request, "upload_token", None)
    if token is None:
        trip = _trip(request, trip_id)
        if not policy.can_contribute(request.user, trip):
            raise HttpError(403, "you cannot add photos to this trip")
        return trip.pk, trip.photo_limit_per_contributor
    # The token reads nothing about trips (row-level security closes `trips_trip` to it, trips
    # 0017, D-410): it learns only the photo limit of a trip it may add photos to; any other
    # trip doesn't exist for it.
    limit = None
    if policy.can_add_photos_with_token(request.user, token, trip_id):
        limit = uploads.token_photo_limit(trip_id)
    if limit is None:
        raise HttpError(404, "trip not found")
    return trip_id, limit


def _origin(request: HttpRequest) -> str:
    if getattr(request, "upload_token", None) is not None:
        return PhotoUpload.Origin.UPLOAD_TOKEN
    if getattr(request, "via_bearer", False):
        return PhotoUpload.Origin.OIDC_BEARER
    return PhotoUpload.Origin.SESSION


def _session(request: HttpRequest, upload_id: uuid.UUID) -> PhotoUpload:
    uploads_ = PhotoUpload.objects.filter(pk=upload_id, owner=request.user)  # type: ignore[misc]
    token = getattr(request, "upload_token", None)
    if token is not None:
        uploads_ = uploads_.filter(upload_token=token)  # its own only (RLS says the same)
    session = uploads_.first()
    if session is None:
        raise HttpError(404, "upload not found")
    return session


def _raise(error: uploads.UploadError):
    raise HttpError(error.status, error.message)


@router.post(
    "/trips/{trip_id}/photos/uploads",
    response={201: PhotoUploadOut},
    operation_id="createPhotoUpload",
    auth=UPLOAD_AUTH,
)
def create_photo_upload(request, trip_id: int, payload: PhotoUploadIn):
    """Start a photo upload to the trip (the owner and participants; Viewers can't). Then send
    the file in chunks as for imports (`PUT /photos/uploads/{id}/chunks/{index}`, header
    `X-Chunk-SHA256`) and complete it; the worker turns it into a photo, which `GET
    /photos/uploads/{id}` then names (`status` done, `media_id`). The companion's upload token
    gets 404 for a trip it can't add photos to (docs/companion-upload.md)."""
    trip_id, photo_limit = _photo_trip(request, trip_id)
    try:
        session = uploads.create_session(
            request.user.pk,
            trip_id,
            photo_limit,
            payload.size,
            origin=_origin(request),
            upload_token=getattr(request, "upload_token", None),
        )
    except uploads.UploadError as error:
        _raise(error)
    return Status(201, session)


@router.get(
    "/photos/uploads/{upload_id}",
    response=PhotoUploadOut,
    operation_id="getPhotoUpload",
    auth=UPLOAD_AUTH,
)
def get_photo_upload(request, upload_id: uuid.UUID):
    return _session(request, upload_id)


@router.put(
    "/photos/uploads/{upload_id}/chunks/{index}",
    response=PhotoUploadOut,
    operation_id="putPhotoChunk",
    auth=UPLOAD_AUTH,
)
def put_photo_chunk(request, upload_id: uuid.UUID, index: int):
    """Body: the raw chunk bytes (application/octet-stream); header X-Chunk-SHA256."""
    session = _session(request, upload_id)
    sha256 = request.headers.get("X-Chunk-SHA256", "")
    if len(sha256) != 64:
        raise HttpError(422, "X-Chunk-SHA256 header required")
    try:
        length = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        raise HttpError(411, "Content-Length required") from None
    try:
        return uploads.receive_chunk(session, index, request, length, sha256)
    except uploads.UploadError as error:
        _raise(error)


@router.post(
    "/photos/uploads/{upload_id}/complete",
    response={202: PhotoUploadOut},
    operation_id="completePhotoUpload",
    auth=UPLOAD_AUTH,
)
def complete_photo_upload(request, upload_id: uuid.UUID):
    try:
        session = uploads.complete(_session(request, upload_id))
    except uploads.UploadError as error:
        _raise(error)
    return Status(202, session)


@router.delete(
    "/photos/uploads/{upload_id}",
    response={204: None},
    operation_id="abortPhotoUpload",
    auth=UPLOAD_AUTH,
)
def abort_photo_upload(request, upload_id: uuid.UUID):
    session = _session(request, upload_id)
    if session.status == PhotoUpload.Status.OPEN:
        uploads.abort(session)
    return Status(204, None)


def _photo_file(request: HttpRequest, media_id: int, which: Literal["display", "thumb"]):
    media = Media.objects.select_related("trip").filter(pk=media_id, trip__isnull=False).first()
    if media is None or media.trip is None or not policy.can_view_trip(request.user, media.trip):
        raise HttpError(404, "photo not found")
    path = store.resolve(media.display_path if which == "display" else media.thumb_path)
    if media.source != Media.Source.LOCAL or path is None:
        raise HttpError(404, "photo not found")
    try:
        handle = path.open("rb")
    except OSError:
        raise HttpError(404, "photo file missing") from None
    response = FileResponse(handle, content_type="image/webp")
    response["Cache-Control"] = CACHE_CONTROL
    response["Content-Disposition"] = "inline"
    response["X-Content-Type-Options"] = "nosniff"
    return response


IMAGE = {"responses": {200: {"description": "WebP image", "content": {"image/webp": {}}}}}


@router.get(
    "/media/{media_id}/display",
    operation_id="getPhotoDisplay",
    response={200: None},
    openapi_extra=IMAGE,
)
def photo_display(request, media_id: int):
    """The photo's display copy (WebP, longest edge at most 2048 px, no metadata). Anyone who
    can see the trip; `Cache-Control: private`."""
    return _photo_file(request, media_id, "display")


@router.get(
    "/media/{media_id}/thumb",
    operation_id="getPhotoThumb",
    response={200: None},
    openapi_extra=IMAGE,
)
def photo_thumb(request, media_id: int):
    """The photo's thumbnail (WebP, longest edge at most 400 px, no metadata)."""
    return _photo_file(request, media_id, "thumb")


@router.put("/trips/{trip_id}/cover", response=CoverOut, operation_id="setTripCover")
def set_trip_cover(request, trip_id: int, payload: CoverIn):
    """Choose the trip's cover from its photos, or clear it (`media_id: null`). Only those who
    edit the trip's core (its owner; the Admin as for other core edits): a participant's photo
    becomes the cover only if the owner picks it."""
    trip = _trip(request, trip_id)
    if not policy.can_set_trip_cover(request.user, trip):
        raise HttpError(403, "only the trip's owner chooses its cover")
    if payload.media_id is not None:
        media = Media.objects.filter(pk=payload.media_id, trip_id=trip.pk).first()
        if media is None:
            raise HttpError(422, "the cover must be one of this trip's photos")
    try:
        with guarded_write():
            updated = Trip.objects.filter(pk=trip.pk).update(
                cover_media_id=payload.media_id, updated_at=timezone.now()
            )
    except TripError as error:
        raise HttpError(error.status, error.message) from None
    if not updated:
        raise HttpError(403, "not allowed")
    return {"cover_media_id": payload.media_id}
