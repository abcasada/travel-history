"""Public sharing API (item 38, D-420; api.md "Public sharing"): turn a trip's public page on or
off, preview it, pick its photos, and one's own public profile.

A trip the caller can't see answers 404; one they may see but not share, 403 (the trips API's
rule, D-81). Turning sharing on while it is off on the server answers 409.
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from django.http import HttpRequest
from ninja import Field, Router, Schema
from ninja.errors import HttpError

from travel.trips.api import TripSharingOut, _trip
from travel.trips.services import TripError

from . import sharing

router = Router(tags=["public sharing"])


class TripSharingIn(Schema):
    """Only the fields sent are changed."""

    mode: Literal["off", "unlisted", "listed"] | None = Field(
        None,
        description="off; an unlisted link; or listed on the owner's public profile. Turning "
        "it off leaves the trip visible to the family",
    )
    description: str | None = Field(
        None, max_length=sharing.DESCRIPTION_MAX, description="the words on the public page"
    )
    show_times: bool | None = Field(
        None,
        description="stops also show their local times (off: dates only, the default)",
    )
    new_link: bool = Field(
        False, description="give the page a new address; the old link stops working"
    )


class PublicPreviewLegOut(Schema):
    mode: str
    first: int = Field(description="index of the leg's first line in `geometry`")
    count: int


class PublicPreviewStopOut(Schema):
    label: str = Field(description="town, region, country: never the place's own name")
    date: dt.date | None
    arrive_time: str | None = Field(None, description="local HH:MM, only with show_times")
    depart_time: str | None = Field(None, description="local HH:MM, only with show_times")


class PublicPreviewNoteOut(Schema):
    author: str | None = Field(description="only when the author agreed to show their name")
    body: str


class PublicPreviewPhotoOut(Schema):
    media_id: int = Field(description="shown through the private /media/{id}/thumb")
    width: int | None
    height: int | None


class PublicPreviewOut(Schema):
    """Exactly what the snapshot builder would publish now (`app.public_preview`), plus how much
    of the trip it leaves out."""

    title: str
    description: str
    start_date: dt.date
    end_date: dt.date
    date_precision: str
    mode: str | None = Field(description="null: not shared yet")
    geometry: dict[str, Any] | None = Field(
        description="GeoJSON MultiLineString: every published leg, simplified and cut around homes"
    )
    legs: list[PublicPreviewLegOut]
    stops: list[PublicPreviewStopOut]
    participants: list[str] = Field(description="names of the people who agreed")
    notes: list[PublicPreviewNoteOut]
    media: list[PublicPreviewPhotoOut]
    attribution: list[str]
    radius_m: int
    unprotected_homes: int = Field(
        description="homes without a map pin of people on the trip (never which or whose): "
        "nothing is published while there are any"
    )
    legs_total: int
    notes_total: int
    photos_total: int
    stops_total: int


class PublicPhotosIn(Schema):
    media_ids: list[int] = Field(
        max_length=500, description="the trip's photos the public page may show; others unpicked"
    )


class PublicPhotosOut(Schema):
    selected: int


class PublicProfileIn(Schema):
    enabled: bool
    slug: str = Field("", max_length=40, description="the address: /u/<slug>")
    display_name: str = Field("", max_length=150)
    bio: str = Field("", max_length=sharing.BIO_MAX, description="a few words about you")
    avatar_media_id: int | None = Field(
        None, description="one of your own photos as the profile picture (its thumbnail)"
    )
    allow_indexing: bool = Field(
        False, description="let search engines index the profile and its listed trips"
    )


class PublicProfileOut(Schema):
    enabled: bool
    slug: str
    display_name: str
    bio: str
    avatar_media_id: int | None = Field(description="shown through the private /media/{id}")
    allow_indexing: bool
    indexing_allowed_at: dt.datetime | None = Field(description="when indexing was allowed")
    path: str | None = Field(description="/u/<slug> while enabled")


def _fail(error: TripError):
    raise HttpError(error.status, error.message)


@router.put("/trips/{trip_id}/sharing", response=TripSharingOut, operation_id="setTripSharing")
def put_sharing(request: HttpRequest, trip_id: int, payload: TripSharingIn):
    trip = _trip(request, trip_id)
    try:
        sharing.set_sharing(
            request.user,
            trip,
            mode=payload.mode,
            description=payload.description,
            show_times=payload.show_times,
            new_link=payload.new_link,
        )
    except TripError as error:
        _fail(error)
    return sharing.sharing_out(request.user, trip)


@router.get(
    "/trips/{trip_id}/sharing/preview",
    response=PublicPreviewOut,
    operation_id="getPublicPreview",
)
def get_preview(request: HttpRequest, trip_id: int):
    trip = _trip(request, trip_id)
    try:
        return sharing.preview(request.user, trip)
    except TripError as error:
        _fail(error)


@router.put(
    "/trips/{trip_id}/sharing/photos",
    response=PublicPhotosOut,
    operation_id="setPublicPhotos",
)
def put_public_photos(request: HttpRequest, trip_id: int, payload: PublicPhotosIn):
    trip = _trip(request, trip_id)
    try:
        return {"selected": sharing.set_public_photos(request.user, trip, payload.media_ids)}
    except TripError as error:
        _fail(error)


@router.get("/public-profile", response=PublicProfileOut, operation_id="getPublicProfile")
def get_public_profile(request: HttpRequest):
    return sharing.profile_out(request.user)


@router.put("/public-profile", response=PublicProfileOut, operation_id="setPublicProfile")
def put_public_profile(request: HttpRequest, payload: PublicProfileIn):
    try:
        return sharing.set_profile(
            request.user,
            enabled=payload.enabled,
            slug=payload.slug,
            display_name=payload.display_name,
            bio=payload.bio,
            avatar_media_id=payload.avatar_media_id,
            allow_indexing=payload.allow_indexing,
        )
    except TripError as error:
        _fail(error)
