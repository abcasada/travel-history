"""Duplicate trips API (work-order item 34, T35, D-320; api.md §17): the duplicate check's
offers, "not the same trip", the merge preview, merging and joining.

Permission rules are `travel.core.policy` (`can_check_duplicates`, `can_merge_trips`,
`can_join_trip`) and again in PostgreSQL (`app.merge_trips` / `app.join_trip` check
`app.can_merge_trips` / `app.can_join_trip`; dismissals have own-only row-level security). A
trip the caller can't see answers 404; Viewers get 403 (they change no trips).
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from django.http import HttpRequest
from ninja import Field, Query, Router, Schema, Status
from ninja.errors import HttpError

from travel.core import policy

from . import duplicates, merge
from .api import PersonRef, UserRef
from .models import Trip
from .services import TripError

router = Router(tags=["trips"])


# --- Schemas ------------------------------------------------------------------------------------


class DuplicateTripOut(Schema):
    id: int
    title: str
    start_date: dt.date
    end_date: dt.date
    visibility: str
    owner: UserRef
    is_owner: bool
    created_at: dt.datetime


class TripDuplicateOut(Schema):
    """A pair that looks like one trip: `trip` is the one the offer is shown on."""

    trip: DuplicateTripOut
    other: DuplicateTripOut
    overlap_days: int
    reason: Literal["people", "owner"] = Field(
        description="people: they share people; owner: nobody listed on one, same owner"
    )
    shared_people: list[PersonRef]
    action: Literal["merge", "join", "join_here"] | None = Field(
        description=(
            "merge: one owner's trips, the caller may edit both; join: the caller may add `trip` "
            "(theirs) to `other`; join_here: the caller may add `other` (theirs) to `trip`; "
            "null: only someone else can act"
        )
    )
    earlier: bool = Field(description="`other` was made before `trip`")


class MergeTripRef(Schema):
    id: int
    title: str
    start_date: dt.date
    end_date: dt.date
    visibility: str
    owner: UserRef
    created_at: dt.datetime


class MergeResultTripOut(Schema):
    title: str
    start_date: dt.date
    end_date: dt.date
    visibility: str


class MergeLegOut(Schema):
    id: int
    mode: str
    label: str
    start_utc: dt.datetime | None
    author: UserRef = Field(description="who the leg belongs to afterwards")
    becomes: Literal["core", "contribution"]
    route_versions: int = Field(description="saved route versions; they move unchanged")


class MergeStopOut(Schema):
    id: int
    name: str


class MergeTagOut(Schema):
    name: str
    author: UserRef


class LegPeopleDroppedOut(Schema):
    leg_id: int
    people: list[PersonRef]


class MergeAudienceOut(Schema):
    survivor_gains: list[UserRef]
    survivor_loses: list[UserRef]
    other_gains: list[UserRef]
    other_loses: list[UserRef]


class MergePreviewOut(Schema):
    """Exactly what a merge (one owner's two trips) or a join (one's own trip into someone
    else's) will do, as the caller sees it; `seen` goes back with the request."""

    kind: Literal["merge", "join"]
    allowed: bool
    refusal: str | None = Field(description="why not, in plain words, when not allowed")
    can_swap: bool = Field(description="the other trip may be kept instead")
    survivor: MergeTripRef
    other: MergeTripRef
    result: MergeResultTripOut
    legs: list[MergeLegOut] = Field(description="the other trip's legs, in order")
    duplicate_legs: list[list[int]] = Field(
        description="[survivor leg, other leg] pairs that look like the same journey"
    )
    stops_moved: int
    stops_left_behind: list[MergeStopOut] = Field(description="join: the survivor's owner's")
    notes: int
    trip_notes: Literal["none", "appended", "note"] = Field(
        description="the other trip's own notes: appended to the survivor's, or a note (join)"
    )
    photos: int
    tracks: int
    tags: list[MergeTagOut]
    tags_already_there: int
    people_added: list[PersonRef] = Field(description="merge: added to the survivor's people")
    people_not_carried: list[PersonRef] = Field(description="join: not on the survivor")
    leg_people_dropped: list[LegPeopleDroppedOut]
    review_flags: int = Field(description="open review flags on the other trip")
    review_flags_fate: Literal["moved", "dropped"]
    sheet_links: int = Field(description="the caller's spreadsheet tabs linked to the other trip")
    sheet_links_fate: Literal["moved", "cleared"]
    frozen_authors: list[UserRef] = Field(
        description="authors of moved contributions who won't be on the survivor (Q-16)"
    )
    audience: MergeAudienceOut
    seen: str


class MergePreviewIn(Schema):
    survivor_id: int
    other_id: int


class MergeIn(Schema):
    survivor_id: int
    other_id: int
    seen: str = Field(max_length=64)


class JoinIn(Schema):
    from_trip_id: int = Field(description="the caller's own trip, moved into this one")
    seen: str = Field(max_length=64)


class MergeMovedOut(Schema):
    legs: int
    stops: int
    notes: int
    photos: int
    tracks: int
    tags: int
    participants: int
    review_flags: int
    photo_uploads: int


class MergeResultOut(Schema):
    kind: Literal["merge", "join"]
    survivor_id: int
    other_id: int
    moved: MergeMovedOut


# --- Helpers -----------------------------------------------------------------------------------


def _family_only(request: HttpRequest) -> None:
    if not policy.can_check_duplicates(request.user):
        raise HttpError(403, "Viewers don't change trips")


def _visible(request: HttpRequest, trip_id: int) -> Trip:
    trip = policy.visible_trips(request.user).filter(pk=trip_id).first()
    if trip is None or not policy.can_view_trip(request.user, trip):
        raise HttpError(404, "trip not found")
    return trip


def _directory(user_ids: set[int]) -> dict[int, dict]:
    return merge._names(user_ids)


def _trip_out(user, trip: Trip, owners: dict[int, dict]) -> dict:
    return {
        "id": trip.pk,
        "title": trip.title,
        "start_date": trip.start_date,
        "end_date": trip.end_date,
        "visibility": trip.visibility,
        "owner": owners[trip.owner_id],
        "is_owner": trip.owner_id == user.pk,
        "created_at": trip.created_at,
    }


def _matches_out(user, matches: list[duplicates.Match]) -> list[dict]:
    owners = _directory({t.owner_id for m in matches for t in (m.trip, m.other)})
    people = {
        p["id"]: p for p in merge._people_refs({p for m in matches for p in m.shared_people})
    }
    return [
        {
            "trip": _trip_out(user, m.trip, owners),
            "other": _trip_out(user, m.other, owners),
            "overlap_days": m.overlap_days,
            "reason": m.reason,
            "shared_people": [people[p] for p in m.shared_people if p in people],
            "action": m.action,
            "earlier": (m.other.created_at, m.other.pk) < (m.trip.created_at, m.trip.pk),
        }
        for m in matches
    ]


def _fail(error: TripError):
    raise HttpError(error.status, error.message)


# --- Endpoints ---------------------------------------------------------------------------------


@router.get(
    "/trips/duplicates", response=list[TripDuplicateOut], operation_id="listTripDuplicates"
)
def list_duplicates(request):
    """Every trip of the caller's that looks like another trip they can see (the review page's
    "Possible duplicates"), minus pairs they said aren't the same trip."""
    _family_only(request)
    return _matches_out(request.user, duplicates.for_user(request.user))


@router.get(
    "/trips/merge/preview", response=MergePreviewOut, operation_id="previewTripMerge"
)
def preview_merge(request, params: Query[MergePreviewIn]):
    """What merging (or joining) `other_id` into `survivor_id` would do. Read-only; answers for
    any two trips the caller can see, with `allowed` and, if not, `refusal`."""
    _family_only(request)
    survivor = _visible(request, params.survivor_id)
    other = _visible(request, params.other_id)
    try:
        return merge.preview(request.user, survivor, other)
    except TripError as error:
        _fail(error)


def _result(result: dict) -> dict:
    return {
        "kind": result["kind"],
        "survivor_id": result["survivor"],
        "other_id": result["other"],
        "moved": result["moved"],
    }


@router.post("/trips/merge", response=MergeResultOut, operation_id="mergeTrips")
def merge_trips(request, payload: MergeIn):
    """Merge two trips of one owner: everything on `other_id` moves to `survivor_id`, which
    keeps its id, and `other_id` is deleted. 409 when the trips changed since the preview."""
    _family_only(request)
    survivor = _visible(request, payload.survivor_id)
    other = _visible(request, payload.other_id)
    if survivor.pk == other.pk:
        raise HttpError(422, "pick two different trips")
    if not policy.can_merge_trips(request.user, survivor, other):
        raise HttpError(403, "only someone who may edit both trips merges them")
    try:
        return _result(merge.apply(request.user, merge.MERGE, survivor, other, payload.seen))
    except TripError as error:
        _fail(error)


@router.post("/trips/{trip_id}/join", response=MergeResultOut, operation_id="joinTrip")
def join_trip(request, trip_id: int, payload: JoinIn):
    """'Join existing trip': move the caller's own trip `from_trip_id` into this trip (someone
    else's, which the caller is on) as their contributions; their trip is then deleted."""
    _family_only(request)
    survivor = _visible(request, trip_id)
    other = _visible(request, payload.from_trip_id)
    if survivor.pk == other.pk:
        raise HttpError(422, "pick two different trips")
    if not policy.can_join_trip(request.user, survivor, other):
        raise HttpError(403, "only the owner of a trip adds it to a trip they are on")
    try:
        return _result(merge.apply(request.user, merge.JOIN, survivor, other, payload.seen))
    except TripError as error:
        _fail(error)


@router.get(
    "/trips/{trip_id}/duplicates",
    response=list[TripDuplicateOut],
    operation_id="getTripDuplicates",
)
def trip_duplicates(request, trip_id: int):
    """Trips that look like this one (the trip page's offer)."""
    _family_only(request)
    trip = _visible(request, trip_id)
    return _matches_out(request.user, duplicates.for_trip(request.user, trip))


@router.post(
    "/trips/{trip_id}/duplicates/{other_id}/dismiss",
    response={204: None},
    operation_id="dismissTripDuplicate",
)
def dismiss_duplicate(request, trip_id: int, other_id: int):
    """'Not the same trip': this pair isn't offered to the caller again."""
    _family_only(request)
    trip = _visible(request, trip_id)
    other = _visible(request, other_id)
    if trip.pk == other.pk:
        raise HttpError(422, "pick two different trips")
    duplicates.dismiss(request.user, trip, other)
    return Status(204, None)
