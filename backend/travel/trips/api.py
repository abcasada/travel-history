"""Trips API (PLAN.md §17): trips, legs and participants (work-order item 6, the core of T18);
tags, stops, notes, photo metadata, GPS tracks, route versions, leg order, bulk edit and list
filters (item 13, the rest of T18).

Permission rules (PLAN.md §6.2-§6.3) are decided in travel.core.policy and enforced again by
row-level security, which also limits every query below to rows the caller may see. A trip the
caller cannot see answers 404 (its existence is not revealed); a visible trip the caller may not
change answers 403. Other users appear only through the family directory: id and display name,
never email or OIDC identity (D-72, D-76).
"""

import datetime as dt
import json
from enum import StrEnum
from typing import Annotated, Any, Literal, NoReturn

from django.http import FileResponse, HttpRequest
from django.utils import timezone
from geojson_pydantic import MultiLineString
from ninja import Field, Query, Router, Schema, Status
from ninja.errors import HttpError
from pydantic import AfterValidator, AwareDatetime

from travel.accounts.models import Person, UserDirectory
from travel.core import policy
from travel.core.choices import DatePrecision, TravelMode, Visibility
from travel.geo.models import Airline, Airport
from travel.media.models import Media
from travel.routing import services as routing
from travel.vehicles.models import Vehicle

from . import map_matching, review_api, route_edits, route_versions, services
from .models import (
    CabinClass,
    Leg,
    Purpose,
    Route,
    RouteSimplified,
    Stop,
    Tag,
    TrackContribution,
    Trip,
    TripNote,
    TripTag,
)
from .services import BulkRefused, TripError
from .sheet import api as sheet_api

router = Router(tags=["trips"])

# Schema names in the OpenAPI document come from class names; Stop.Kind would clash with the
# import batch's Kind enum.
StopKind = StrEnum("StopKind", [(value.upper(), value) for value in Stop.Kind.values])
# Trip.Status would clash with FlightRecord.Status: the generated client got one "Status" type
# holding the flight record's values, so the trip list couldn't filter by status (D-113).
TripStatus = StrEnum("TripStatus", [(value.upper(), value) for value in Trip.Status.values])
# Purposes never default to public: nothing renders public trips before T37 (D-109).
PurposeVisibility = StrEnum(
    "PurposeVisibility", [(v.upper(), v) for v in Visibility.values if v != Visibility.PUBLIC]
)


# --- Output schemas ---------------------------------------------------------------------------


class UserRef(Schema):
    """Another account as the family sees it (the directory, D-76)."""

    id: int
    display_name: str


class PersonRef(Schema):
    id: int
    display_name: str
    nickname: str = Field("", description="what the family calls them; empty if none")


class PurposeRef(Schema):
    id: int
    name: str


class VehicleRef(Schema):
    id: int
    label: str


class AirlineRef(Schema):
    id: int
    name: str
    code: str = Field(description="IATA, else ICAO, else empty")


class AirportRef(Schema):
    id: int
    name: str
    code: str = Field(description="IATA, else ICAO, else the ident")


class TripTagOut(Schema):
    """A tag on a trip. Tags are per user: the owner's are the trip's main tags (`by_owner`),
    participants' own tags are shown with their author."""

    id: int = Field(description="the tag's id")
    name: str
    color: str
    author: UserRef
    by_owner: bool


class TripAccessOut(Schema):
    """What the caller may do with this trip, from `policy.trip_access` (item 33, D-300): the UI
    shows exactly these controls and never re-implements a rule."""

    edit: bool = Field(description="title, dates, purpose, visibility, notes (the trip's core)")
    delete: bool
    contribute: bool = Field(description="add notes, photos, own legs and own tags")
    add_leg: Literal["core", "contribution"] | None = Field(
        description="what a leg the caller adds becomes; null: they can't add one"
    )
    edit_people: bool = Field(description="add or remove people, and anyone's per-leg people")
    edit_stops: bool
    reorder_legs: bool
    set_cover: bool
    set_my_legs: bool = Field(description='"I was on this leg" for the caller\'s own person')
    review_flags: bool = Field(description="see and resolve this trip's review flags")
    merge: bool = Field(
        description="merge this trip with another of its owner's trips (item 34, D-320)"
    )
    join: bool = Field(
        description="add one of the caller's own trips to this one, as their contributions"
    )
    transfer: bool = Field(
        description="offer this trip to another account (its owner, Viewers too; item 35)"
    )
    reassign: bool = Field(
        description="change its owner directly, without an offer (the Admin, item 47)"
    )
    share: bool = Field(
        description="share it publicly, change how, or stop (its owner, an Admin or Member; "
        "item 38)"
    )
    read_only: Literal["viewer", "not_on_trip"] | None = Field(
        description="why contribute is false: a Viewer, or not on the trip; null when it is true"
    )


class TripSharingOut(Schema):
    """Public sharing (item 38, D-420); only for the trip's core editors (§6.3: the owner, or
    the Admin, who may read but not change it) and its owner whatever their role (who may turn
    it off, D-450)."""

    mode: Literal["off", "unlisted", "listed"] = Field(
        description="off; an unlisted link; or listed on the owner's public profile"
    )
    available: bool = Field(description="public sharing is on on this server")
    can_change: bool = Field(description="the caller may change it (the trip's owner)")
    can_withdraw: bool = Field(
        description="the caller may turn it off (the trip's owner, whatever their role)"
    )
    path: str | None = Field(description="the public page, /t/<slug>; null while off")
    profile_path: str | None = Field(
        description="/u/<profile>/<slug> while listed and the caller's profile is on"
    )
    description: str = Field(description="the owner's words for the public page")
    show_times: bool = Field(
        description="stops show their local times as well as dates (off: dates only)"
    )
    published_at: dt.datetime | None = Field(description="when the public page was last built")
    pending: bool = Field(description="a change waits for the next build (seconds)")
    failed: bool = Field(description="the last build failed: the page is withdrawn")
    radius_m: int = Field(
        description="privacy zones: routes are cut at least this far around every pinned home"
    )
    unprotected_homes: int = Field(
        description="homes without a map pin of people on the trip: none of them is a privacy "
        "zone, so nothing is published (and sharing can't be turned on) until each has a pin"
    )


class TripOut(Schema):
    id: int
    title: str
    start_date: dt.date
    end_date: dt.date
    date_precision: str
    status: TripStatus
    visibility: str
    source: str
    locked: bool
    needs_review: bool
    purpose: PurposeRef | None
    owner: UserRef
    is_owner: bool
    cover_media_id: int | None
    tags: list[TripTagOut]
    created_at: dt.datetime
    updated_at: dt.datetime
    access: TripAccessOut


class TripPageOut(Schema):
    count: int
    items: list[TripOut]


class LegOut(Schema):
    id: int
    trip_id: int
    sequence: int
    mode: str
    start_utc: dt.datetime | None
    start_tz: str
    end_utc: dt.datetime | None
    end_tz: str
    time_precision: str
    origin_label: str
    destination_label: str
    origin_stop_id: int | None
    destination_stop_id: int | None
    vehicle: VehicleRef | None = Field(
        description="null when the leg has no vehicle or the caller can't see it (hidden)"
    )
    author: UserRef
    is_contribution: bool
    participant_scope: str
    current_route_id: int | None
    distance_m: float | None
    airline_id: int | None
    airline: AirlineRef | None = Field(description="reference data for airline_id")
    flight_number: str
    origin_airport_id: int | None
    destination_airport_id: int | None
    origin_airport: AirportRef | None
    destination_airport: AirportRef | None
    aircraft_type_id: int | None
    aircraft_registration: str
    seat: str
    cabin_class: str
    notes: str = Field(description="private free text; never in a public snapshot")
    participant_ids: list[int] = Field(description="people effectively on this leg")
    can_edit: bool
    can_delete: bool = Field(
        description="can_edit, or the trip owner for a leg whose author left the trip (Q-16)"
    )


class ParticipantOut(Schema):
    person: PersonRef
    on_trip: bool = Field(description="a trip-level participant (else only on some legs)")
    public_consent: bool | None = Field(description="null unless on_trip")
    leg_ids: list[int]
    is_me: bool
    can_set_consent: bool


class PlaceOut(Schema):
    id: int
    name: str
    address: str
    lon: float
    lat: float
    country_code: str


class StopOut(Schema):
    id: int
    trip_id: int
    leg_id: int | None
    kind: str
    arrive_utc: dt.datetime | None
    depart_utc: dt.datetime | None
    tz: str
    time_precision: str = Field(description="exact; day, month or year: a date-only stop")
    notes: str = Field(description="private free text; never in a public snapshot")
    place: PlaceOut
    author: UserRef
    can_edit: bool


class TripDetailOut(TripOut):
    notes: str
    photo_limit_per_contributor: int
    edited_in_app_at: dt.datetime | None
    sharing: TripSharingOut | None
    participants: list[ParticipantOut]
    legs: list[LegOut]
    stops: list[StopOut]


class TagOut(Schema):
    """One of the caller's own tag definitions."""

    id: int
    name: str
    color: str
    trip_count: int = Field(description="trips the caller has put this tag on and can see")


class PurposeOut(Schema):
    id: int
    name: str
    default_visibility: str
    sort: int
    archived: bool


class TripTagDetailOut(TripTagOut):
    can_remove: bool


class ContributionOut(Schema):
    id: int
    trip_id: int
    author: UserRef
    public_consent: bool
    created_at: dt.datetime
    can_edit: bool = Field(description="the author, while they may still contribute")
    can_delete: bool = Field(description="can_edit, or the trip owner once the author left")


class NoteOut(ContributionOut):
    body: str
    updated_at: dt.datetime


class TrackOut(ContributionOut):
    start_utc: dt.datetime
    end_utc: dt.datetime
    route_id: int | None = Field(description="built later from the author's own points (T22)")


class MediaOut(ContributionOut):
    """Photo metadata. Files are served by the photo endpoints (T31), never by path."""

    leg_id: int | None
    stop_id: int | None
    source: str
    width: int | None
    height: int | None
    captured_at: dt.datetime | None
    captured_tz: str
    caption: str
    public_selected: bool


class RouteOut(Schema):
    """One frozen version of a leg's route (never recomputed or changed, rule 5)."""

    id: int
    leg_id: int
    version: int
    kind: str
    engine: str
    engine_version: str
    engine_data_date: dt.date | None
    attribution: str = Field(description="the routing provider's credit; show it with the route")
    produced_at: dt.datetime
    created_by: UserRef
    length_m: float
    note: str
    is_current: bool
    sources: list[dict[str, Any]] = Field(
        description="hand-edited versions: per source {source: proposal|version|drawn, engine, "
        "points, verified}; map-matched: one {source: history, engine, points, thinned, "
        "matched_points, windows, verified, gaps: [{after_point, before_point, reason, "
        "length_m}]} (gaps: stretches kept as GPS straight segments)"
    )


class RouteVersionIn(Schema):
    waypoints: list[list[float]] = Field(
        min_length=2,
        max_length=25,
        description="the [lon, lat] waypoints of a proposal from POST /routing/route, unchanged",
    )
    note: str = Field("", max_length=255)


Coordinate = list[float]


class ProposalPiece(Schema):
    """Points start..end (inclusive) of the caller's cached proposal for these waypoints."""

    source: Literal["proposal"]
    waypoints: list[Coordinate] = Field(min_length=2, max_length=25)
    start: int = Field(ge=0)
    end: int = Field(ge=0)


class VersionPiece(Schema):
    """Points start..end (inclusive) of a saved version of the same leg."""

    source: Literal["version"]
    route_id: int
    start: int = Field(ge=0)
    end: int = Field(ge=0)


class DrawnPiece(Schema):
    """Points from the client, saved as unverified. `engine` names the provider whose expired
    proposal these points were, so its credit is kept."""

    source: Literal["drawn"]
    coordinates: list[Coordinate] = Field(min_length=1, max_length=route_edits.MAX_DRAWN_POINTS)
    engine: Literal["valhalla", "ors", "osrm-fossgis"] | None = None


RoutePiece = Annotated[ProposalPiece | VersionPiece | DrawnPiece, Field(discriminator="source")]


class EditedRouteIn(Schema):
    pieces: list[RoutePiece] = Field(
        min_length=1,
        max_length=route_edits.MAX_PIECES,
        description="the edited line in order; joins with identical points are merged",
    )
    waypoints: list[Coordinate] = Field(
        min_length=2,
        max_length=route_edits.MAX_CONTROL_POINTS,
        description="the editor's always-visible anchors, start to end: the version's control "
        "points",
    )
    note: str = Field("", max_length=255)


class ExpiredPiecesOut(Schema):
    detail: str
    expired: list[int] = Field(description="positions in `pieces` whose proposal expired")


class MapMatchOut(Schema):
    """One attempt to match the leg to roads (routing.md §13.3, D-270)."""

    id: int
    status: str = Field(description="queued | matched | failed")
    reason: str = Field(
        description="when failed: no_points | outside_coverage | no_match | unavailable | "
        "superseded | not_eligible"
    )
    trigger: str = Field(description="confirm | manual | backfill")
    route_id: int | None = Field(description="the map_matched version it made")
    stats: dict[str, Any] = Field(
        description="counts: points, thinned, matched_points, requests, windows, gaps, seconds"
    )
    created_at: dt.datetime
    finished_at: dt.datetime | None


class MapMatchStateOut(Schema):
    can_request: bool = Field(
        description="the caller may ask to match this leg: its points owner (the trip owner, "
        "or a contributed leg's author), a drive or bus leg with start and end times"
    )
    latest: MapMatchOut | None = Field(description="the caller's newest attempt, if any")
    gps_line_from_other: bool = Field(
        description="the caller may match the leg, but its current GPS line was made from "
        "someone else's location history (e.g. a transferred trip): it isn't matched "
        "automatically, and Match to roads would use the caller's own history (D-410)"
    )


class RouteDetailOut(RouteOut):
    waypoints: list[dict[str, Any]] = Field(description="ordered control points {lon, lat, role}")
    geometry: MultiLineString


class BulkRefusalOut(Schema):
    trip_id: int
    reason: str


class BulkRefusedOut(Schema):
    detail: str
    refused: list[BulkRefusalOut]


class MapTripOut(Schema):
    id: int
    title: str
    start_date: dt.date
    end_date: dt.date
    is_owner: bool


class MapStopOut(Schema):
    id: int
    trip_id: int
    kind: str
    name: str
    lon: float
    lat: float


class MapLegOut(Schema):
    id: int
    trip_id: int
    sequence: int
    mode: str
    coordinates: list[list[float]] = Field(
        description="[lon, lat] pairs; a straight origin-destination pair until routes exist"
    )
    routed: bool = Field(description="false: a straight line between the leg's end points")


class TripMapOut(Schema):
    trips: list[MapTripOut]
    stops: list[MapStopOut]
    legs: list[MapLegOut]
    truncated: bool = Field(description="more trips matched than MAP_TRIP_LIMIT; newest kept")


# --- Input schemas ----------------------------------------------------------------------------


def _not_public_here(value: Visibility) -> Visibility:
    # A trip becomes public only through its sharing settings (`PUT /trips/{id}/sharing`, item
    # 38, D-420), never as it is made or in bulk (D-109): the owner sees the preview and who
    # agreed first.
    if value == Visibility.PUBLIC:
        raise ValueError(services.PUBLIC_ONLY_BY_SHARING)
    return value


# Validation only: the schema still lists every visibility (trips already stored keep theirs).
SettableVisibility = Annotated[Visibility, AfterValidator(_not_public_here)]


class TripIn(Schema):
    title: str = Field(min_length=1, max_length=200)
    start_date: dt.date
    end_date: dt.date
    date_precision: DatePrecision | None = None
    purpose_id: int | None = None
    visibility: SettableVisibility | None = Field(
        None,
        description="default: the purpose's default visibility, else participants; never "
        "public (share it afterwards)",
    )
    notes: str | None = None
    photo_limit_per_contributor: int | None = Field(None, ge=0, le=1000)


class TripPatchIn(Schema):
    """Only the fields sent are changed."""

    title: str | None = Field(None, min_length=1, max_length=200)
    start_date: dt.date | None = None
    end_date: dt.date | None = None
    date_precision: DatePrecision | None = None
    purpose_id: int | None = None
    visibility: Visibility | None = Field(
        None,
        description="public only as it is already (sharing is turned on with "
        "PUT /trips/{id}/sharing); another value stops a public trip's sharing",
    )
    notes: str | None = None
    photo_limit_per_contributor: int | None = Field(None, ge=0, le=1000)


class TripFilterIn(Schema):
    """Each list filter (repeat the parameter) matches any of its values; different filters
    must all match."""

    start: dt.date | None = Field(None, alias="from", description="trips ending on or after")
    end: dt.date | None = Field(None, alias="to", description="trips starting on or before")
    visibility: Visibility | None = None
    status: TripStatus | None = None
    person: int | None = Field(None, description="trips this person is on")
    q: str | None = Field(None, max_length=200, description="text in the title")
    purpose: list[int] | None = Field(None, description="purpose ids")
    tag: list[int] | None = Field(None, description="tag ids (anyone's tag on the trip)")
    vehicle: list[int] | None = Field(None, description="trips with a leg in this vehicle")
    mode: list[TravelMode] | None = Field(None, description="trips with a leg of this mode")
    bbox: str | None = Field(
        None,
        max_length=100,
        description="minLon,minLat,maxLon,maxLat (WGS84; minLon > maxLon crosses the "
        "antimeridian): a current route, airport or stop inside",
    )


class TripListIn(TripFilterIn):
    limit: int = Field(100, ge=1, le=500)
    offset: int = Field(0, ge=0)


class LegFieldsIn(Schema):
    start_utc: AwareDatetime | None = None
    start_tz: str | None = Field(None, max_length=64, description="IANA zone name")
    end_utc: AwareDatetime | None = None
    end_tz: str | None = Field(None, max_length=64, description="IANA zone name")
    time_precision: DatePrecision | None = None
    origin_label: str | None = Field(None, max_length=200)
    destination_label: str | None = Field(None, max_length=200)
    origin_stop_id: int | None = Field(None, description="a stop of the same trip")
    destination_stop_id: int | None = Field(None, description="a stop of the same trip")
    vehicle_id: int | None = Field(None, description="a vehicle the caller can see")
    participant_scope: Leg.ParticipantScope | None = Field(
        None, description="core legs only; a contributed leg is always 'author'"
    )
    airline_id: int | None = None
    flight_number: str | None = Field(None, max_length=16)
    origin_airport_id: int | None = None
    destination_airport_id: int | None = None
    aircraft_type_id: int | None = None
    aircraft_registration: str | None = Field(None, max_length=16)
    seat: str | None = Field(None, max_length=8)
    cabin_class: CabinClass | None = None
    notes: str | None = Field(None, max_length=20_000, description="null clears")


class LegIn(LegFieldsIn):
    mode: TravelMode


class LegPatchIn(LegFieldsIn):
    """Only the fields sent are changed."""

    mode: TravelMode | None = None


class ParticipantIn(Schema):
    person_id: int


class ConsentIn(Schema):
    public_consent: bool


class LegParticipationIn(Schema):
    on_leg: bool


class LegOrderIn(Schema):
    leg_ids: list[int] = Field(max_length=1000, description="every leg of the trip, in order")


class TagIn(Schema):
    name: str = Field(min_length=1, max_length=64)
    color: str = Field("", max_length=7, description="#rrggbb or empty")


class TagPatchIn(Schema):
    name: str | None = Field(None, min_length=1, max_length=64)
    color: str | None = Field(None, max_length=7)


class PurposeIn(Schema):
    name: str = Field(min_length=1, max_length=64)
    default_visibility: PurposeVisibility = PurposeVisibility.PARTICIPANTS  # type: ignore[attr-defined]  # functional StrEnum
    sort: int | None = Field(None, ge=0, le=32767, description="default: last")


class PurposePatchIn(Schema):
    """Only the fields sent are changed. Archived purposes stay on their trips but aren't
    offered for new ones."""

    name: str | None = Field(None, min_length=1, max_length=64)
    default_visibility: PurposeVisibility | None = None
    sort: int | None = Field(None, ge=0, le=32767)
    archived: bool | None = None


class TripTagIn(Schema):
    """One of the caller's own tags: by id, or by name (created if they have none by that name)."""

    tag_id: int | None = None
    name: str | None = Field(None, min_length=1, max_length=64)


class NoteIn(Schema):
    body: str = Field(min_length=1, max_length=20_000)
    public_consent: bool = False


class NotePatchIn(Schema):
    body: str | None = Field(None, min_length=1, max_length=20_000)
    public_consent: bool | None = None


class TrackIn(Schema):
    start_utc: AwareDatetime
    end_utc: AwareDatetime
    public_consent: bool = False


class TrackPatchIn(Schema):
    start_utc: AwareDatetime | None = None
    end_utc: AwareDatetime | None = None
    public_consent: bool | None = None


class NewPlaceIn(Schema):
    name: str = Field("", max_length=200)
    address: str = Field("", max_length=300)
    lon: float = Field(ge=-180, le=180)
    lat: float = Field(ge=-90, le=90)


class StopFieldsIn(Schema):
    leg_id: int | None = None
    arrive_utc: AwareDatetime | None = None
    depart_utc: AwareDatetime | None = None
    tz: str | None = Field(None, max_length=64, description="IANA zone name")
    place_id: int | None = Field(
        None, description="a place the caller owns, or already on the trip"
    )
    place: NewPlaceIn | None = Field(None, description="or a new place, owned by the caller")
    notes: str | None = Field(None, max_length=20_000, description="null clears")


class StopIn(StopFieldsIn):
    kind: StopKind


class StopPatchIn(StopFieldsIn):
    """Only the fields sent are changed."""

    kind: StopKind | None = None


class MediaPatchIn(Schema):
    caption: str | None = Field(None, max_length=500)
    public_consent: bool | None = None
    leg_id: int | None = Field(None, description="a leg of the same trip")
    stop_id: int | None = Field(None, description="a stop of the same trip")


class BulkTripsIn(Schema):
    """Fields left out are not changed; `purpose_id: null` clears the purpose. Tags are the
    caller's own."""

    trip_ids: list[int] = Field(min_length=1, max_length=500)
    purpose_id: int | None = None
    visibility: SettableVisibility | None = None
    add_tag_ids: list[int] = Field(default_factory=list, max_length=50)
    remove_tag_ids: list[int] = Field(default_factory=list, max_length=50)
    add_person_ids: list[int] = Field(default_factory=list, max_length=50)
    remove_person_ids: list[int] = Field(default_factory=list, max_length=50)


# --- Lookups (both layers: row-level security hides rows, policy agrees) ---------------------


def _fail(error: TripError) -> NoReturn:
    raise HttpError(error.status, error.message)


def _trip(request: HttpRequest, trip_id: int) -> Trip:
    trip = policy.visible_trips(request.user).select_related("purpose").filter(pk=trip_id).first()
    if trip is None or not policy.can_view_trip(request.user, trip):
        raise HttpError(404, "trip not found")
    return trip


def _leg(request: HttpRequest, leg_id: int) -> Leg:
    leg = Leg.objects.select_related("trip", "trip__purpose").filter(pk=leg_id).first()
    if leg is None or not policy.can_view_trip(request.user, leg.trip):
        raise HttpError(404, "leg not found")
    return leg


def _person(request: HttpRequest, person_id: int) -> Person:
    try:
        return services.visible_person(request.user, person_id)
    except TripError as error:
        _fail(error)


def _changes(payload: Schema) -> dict[str, Any]:
    return payload.model_dump(exclude_unset=True)


# --- Presenters --------------------------------------------------------------------------------


def _directory(user_ids: set[int]) -> dict[int, dict]:
    rows = UserDirectory.objects.filter(pk__in=user_ids).values("id", "display_name")
    found = {row["id"]: row for row in rows}
    return {uid: found.get(uid, {"id": uid, "display_name": ""}) for uid in user_ids}


def _trip_tags(trips: list[Trip]) -> dict[int, list[dict]]:
    """Tags per trip: the owner's (main tags) first, then participants' own, by name."""
    owner_of = {t.pk: t.owner_id for t in trips}
    rows = list(TripTag.objects.filter(trip_id__in=owner_of).select_related("tag"))
    authors = _directory({r.author_id for r in rows})
    rows.sort(key=lambda r: (r.author_id != owner_of[r.trip_id], r.tag.name.lower(), r.pk))
    tags: dict[int, list[dict]] = {pk: [] for pk in owner_of}
    for row in rows:
        tags[row.trip_id].append(
            {
                "id": row.tag_id,
                "name": row.tag.name,
                "color": row.tag.color,
                "author": authors[row.author_id],
                "by_owner": row.author_id == owner_of[row.trip_id],
            }
        )
    return tags


def _trip_summary(
    user,
    trip: Trip,
    owners: dict[int, dict],
    tags: dict[int, list[dict]],
    on_trip: set[int] | None = None,
) -> dict:
    """`on_trip`: the page's trips the caller is on (`policy.participating_trip_ids`), so the
    access block of a list costs no query per trip; omitted, the policy looks it up."""
    purpose = trip.purpose  # row-level security leaves it None if the caller can't see it
    return {
        "id": trip.pk,
        "title": trip.title,
        "start_date": trip.start_date,
        "end_date": trip.end_date,
        "date_precision": trip.date_precision,
        "status": trip.status,
        "visibility": trip.visibility,
        "source": trip.source,
        "locked": trip.locked,
        "needs_review": trip.needs_review,
        "purpose": {"id": purpose.pk, "name": purpose.name} if purpose else None,
        "owner": owners[trip.owner_id],
        "is_owner": trip.owner_id == user.pk,
        "cover_media_id": trip.cover_media_id,
        "tags": tags.get(trip.pk, []),
        "created_at": trip.created_at,
        "updated_at": trip.updated_at,
        "access": policy.trip_access(
            user, trip, on_trip=None if on_trip is None else trip.pk in on_trip
        ),
    }


def _visible_vehicles(user, vehicle_ids: set[int]) -> dict[int, dict]:
    vehicles = Vehicle.objects.filter(pk__in=vehicle_ids)
    return {
        v.pk: {"id": v.pk, "label": str(v)} for v in vehicles if policy.can_view_vehicle(user, v)
    }


def _airlines(ids: set[int]) -> dict[int, dict]:
    """Reference data (no RLS): names and codes for the flight legs shown."""
    rows = Airline.objects.filter(pk__in=ids).only("name", "iata", "icao") if ids else []
    return {a.pk: {"id": a.pk, "name": a.name, "code": a.iata or a.icao} for a in rows}


def _airports(ids: set[int]) -> dict[int, dict]:
    rows = (
        Airport.objects.filter(pk__in=ids).only("name", "iata_code", "icao_code", "ident")
        if ids
        else []
    )
    return {
        a.pk: {"id": a.pk, "name": a.name, "code": a.iata_code or a.icao_code or a.ident}
        for a in rows
    }


def _visible_people(user, person_ids: set[int]) -> dict[int, Person]:
    people = Person.objects.filter(pk__in=person_ids)
    return {p.pk: p for p in people if policy.can_view_person(user, p)}


def _place(place) -> dict:
    return {
        "id": place.pk,
        "name": place.name,
        "address": place.address,
        "lon": place.point.x,
        "lat": place.point.y,
        "country_code": place.country_code,
    }


def _stops(trip: Trip) -> list[Stop]:
    stops = Stop.objects.filter(trip=trip).select_related("place")
    return sorted(
        stops, key=lambda s: (s.arrive_utc is None, s.arrive_utc or dt.datetime.min, s.pk)
    )


def _stop(stop: Stop, authors: dict[int, dict], can_edit: bool) -> dict:
    return {
        "id": stop.pk,
        "trip_id": stop.trip_id,
        "leg_id": stop.leg_id,
        "kind": stop.kind,
        "arrive_utc": stop.arrive_utc,
        "depart_utc": stop.depart_utc,
        "tz": stop.tz,
        "time_precision": stop.time_precision,
        "notes": stop.notes,
        "place": _place(stop.place),
        "author": authors[stop.author_id],
        "can_edit": can_edit,
    }


def _stop_out(user, stop: Stop) -> dict:
    return _stop(stop, _directory({stop.author_id}), policy.can_edit_stops(user, stop.trip))


class _TripView:
    """Everything shown about one trip's legs and people, loaded once."""

    def __init__(self, user, trip: Trip):
        self.user = user
        self.trip = trip
        self.legs = list(Leg.objects.filter(trip=trip).order_by("sequence", "pk"))
        for leg in self.legs:
            leg.trip = trip
        self.part = services.participation(trip, self.legs)
        everyone = set(self.part.trip_level).union(*self.part.legs.values())
        self.people = _visible_people(user, everyone)
        self.vehicles = _visible_vehicles(user, {g.vehicle_id for g in self.legs if g.vehicle_id})
        self.authors = _directory({g.author_id for g in self.legs})
        self.airlines = _airlines({g.airline_id for g in self.legs if g.airline_id})
        self.airports = _airports(
            {a for g in self.legs for a in (g.origin_airport_id, g.destination_airport_id) if a}
        )

    def leg(self, leg: Leg) -> dict:
        return {
            **{
                field: getattr(leg, field)
                for field in (
                    "id",
                    "trip_id",
                    "sequence",
                    "mode",
                    "start_utc",
                    "start_tz",
                    "end_utc",
                    "end_tz",
                    "time_precision",
                    "origin_label",
                    "destination_label",
                    "origin_stop_id",
                    "destination_stop_id",
                    "is_contribution",
                    "participant_scope",
                    "current_route_id",
                    "distance_m",
                    "airline_id",
                    "flight_number",
                    "origin_airport_id",
                    "destination_airport_id",
                    "aircraft_type_id",
                    "aircraft_registration",
                    "seat",
                    "cabin_class",
                    "notes",
                )
            },
            "vehicle": self.vehicles.get(leg.vehicle_id) if leg.vehicle_id else None,
            "airline": self.airlines.get(leg.airline_id),
            "origin_airport": self.airports.get(leg.origin_airport_id),
            "destination_airport": self.airports.get(leg.destination_airport_id),
            "author": self.authors[leg.author_id],
            "participant_ids": sorted(p for p in self.part.legs[leg.pk] if p in self.people),
            "can_edit": policy.can_edit_leg(self.user, leg),
            "can_delete": policy.can_delete_leg(self.user, leg),
        }

    def participants(self) -> list[dict]:
        rows = []
        for person_id, person in self.people.items():
            row = self.part.trip_level.get(person_id)
            rows.append(
                {
                    "person": {
                        "id": person.pk,
                        "display_name": person.display_name,
                        "nickname": person.nickname,
                    },
                    "on_trip": row is not None,
                    "public_consent": row.public_consent if row else None,
                    "leg_ids": [g.pk for g in self.legs if person_id in self.part.legs[g.pk]],
                    "is_me": person_id == self.user.person_id,
                    "can_set_consent": row is not None
                    and policy.can_set_participant_consent(self.user, self.trip, person),
                    "_order": (row is None, row.pk if row else 0, person.display_name),
                }
            )
        rows.sort(key=lambda r: r.pop("_order"))
        return rows

    def participant(self, person_id: int) -> dict:
        for row in self.participants():
            if row["person"]["id"] == person_id:
                return row
        raise HttpError(404, "not a participant")

    def leg_by_id(self, leg_id: int) -> dict:
        return self.leg(next(g for g in self.legs if g.pk == leg_id))

    def detail(self) -> dict:
        user, trip = self.user, self.trip
        sharing = None
        if policy.can_view_trip_sharing(user, trip):
            from travel.public.sharing import sharing_out

            sharing = sharing_out(user, trip)
        stops = _stops(trip)
        stop_authors = _directory({stop.author_id for stop in stops})
        can_edit_stops = policy.can_edit_stops(user, trip)
        return {
            **_trip_summary(user, trip, _directory({trip.owner_id}), _trip_tags([trip])),
            "notes": trip.notes,
            "photo_limit_per_contributor": trip.photo_limit_per_contributor,
            "edited_in_app_at": trip.edited_in_app_at,
            "sharing": sharing,
            "participants": self.participants(),
            "legs": [self.leg(g) for g in self.legs],
            "stops": [_stop(stop, stop_authors, can_edit_stops) for stop in stops],
        }


# --- Trips -----------------------------------------------------------------------------------


def _filtered_trips(request, params: TripFilterIn):
    """Visible trips narrowed by the list filters (shared by the list and the map)."""
    vehicles = None
    if params.vehicle:
        vehicles = services.visible_vehicle_ids(request.user, params.vehicle)
    try:
        return services.filter_trips(
            policy.visible_trips(request.user).select_related("purpose"),
            start=params.start,
            end=params.end,
            visibility=params.visibility,
            status=params.status,
            person_id=params.person,
            text=params.q,
            purpose_ids=params.purpose,
            tag_ids=params.tag,
            vehicle_ids=vehicles,
            modes=params.mode,
            bbox=params.bbox,
        )
    except TripError as error:
        _fail(error)


# Before /trips/{trip_id}, which would otherwise take the file name for an id.
@router.get(
    "/trips/sheet-template.xlsx",
    operation_id="getTripSheetTemplate",
    openapi_extra=sheet_api.TEMPLATE_DOC,
)
def trip_sheet_template(request):
    """The trip spreadsheet template (docs/trips/trip-template.xlsx, SYNTHETIC example tab;
    docs/design/trip-sheet.md §28)."""
    return FileResponse(
        sheet_api.TEMPLATE.open("rb"),
        as_attachment=True,
        filename="trip-template.xlsx",
        content_type=sheet_api.XLSX,
    )


@router.get("/trips", response=TripPageOut, operation_id="listTrips")
def list_trips(request, params: Query[TripListIn]):
    """Trips the caller can see (PLAN.md §6.2), newest first."""
    qs = _filtered_trips(request, params)
    count = qs.count()
    page = list(qs.order_by("-start_date", "-pk")[params.offset : params.offset + params.limit])
    owners = _directory({t.owner_id for t in page})
    tags = _trip_tags(page)
    on_trip = policy.participating_trip_ids(request.user, [t.pk for t in page])
    return {
        "count": count,
        "items": [_trip_summary(request.user, t, owners, tags, on_trip) for t in page],
    }


MAP_TRIP_LIMIT = 2000
MAP_ROUTE_ZOOM = 9  # route_simplified bucket for the GeoJSON trip map (~300 m tolerance)


def _leg_end(stop: Stop | None, airport) -> list[float] | None:
    point = stop.place.point if stop is not None else airport.point if airport else None
    return [point.x, point.y] if point is not None else None


# Registered before /trips/{trip_id}.
@router.get("/trips/map", response=TripMapOut, operation_id="getTripMap")
def trip_map(request, params: Query[TripFilterIn]):
    """The filtered trips' stops and legs for the map home (work-order item 20). A leg with a
    current route is drawn from its simplified copy (zoom bucket 9, item 25); others are
    straight lines between their end points (stop places, else airports). Trip vector tiles
    from `route_simplified` replace this later (docs/design/frontend-patterns.md "Map layers")."""
    qs = _filtered_trips(request, params).order_by("-start_date", "-pk")
    trips = list(qs[: MAP_TRIP_LIMIT + 1])
    truncated = len(trips) > MAP_TRIP_LIMIT
    trips = trips[:MAP_TRIP_LIMIT]
    ids = [t.pk for t in trips]
    stops = Stop.objects.filter(trip_id__in=ids).select_related("place").order_by("trip_id", "pk")
    legs = list(
        Leg.objects.filter(trip_id__in=ids)
        .select_related(
            "origin_stop__place",
            "destination_stop__place",
            "origin_airport",
            "destination_airport",
        )
        .order_by("trip_id", "sequence", "pk")
    )
    routed = {
        s.route_id: [list(c) for line in s.geom.coords for c in line]
        for s in RouteSimplified.objects.filter(
            route_id__in=[leg.current_route_id for leg in legs if leg.current_route_id],
            zoom=MAP_ROUTE_ZOOM,
        )
    }
    leg_rows = []
    for leg in legs:
        line = routed.get(leg.current_route_id)
        if line and len(line) >= 2:
            leg_rows.append(
                {
                    "id": leg.pk,
                    "trip_id": leg.trip_id,
                    "sequence": leg.sequence,
                    "mode": leg.mode,
                    "coordinates": line,
                    "routed": True,
                }
            )
            continue
        start = _leg_end(leg.origin_stop, leg.origin_airport)
        end = _leg_end(leg.destination_stop, leg.destination_airport)
        if start and end:
            leg_rows.append(
                {
                    "id": leg.pk,
                    "trip_id": leg.trip_id,
                    "sequence": leg.sequence,
                    "mode": leg.mode,
                    "coordinates": [start, end],
                    "routed": False,
                }
            )
    return {
        "trips": [
            {
                "id": t.pk,
                "title": t.title,
                "start_date": t.start_date,
                "end_date": t.end_date,
                "is_owner": t.owner_id == request.user.pk,
            }
            for t in trips
        ],
        "stops": [
            {
                "id": s.pk,
                "trip_id": s.trip_id,
                "kind": s.kind,
                "name": s.place.name,
                "lon": s.place.point.x,
                "lat": s.place.point.y,
            }
            for s in stops
        ],
        "legs": leg_rows,
        "truncated": truncated,
    }


@router.post("/trips", response={201: TripDetailOut}, operation_id="createTrip")
def create_trip(request, payload: TripIn):
    """Members and the Admin create trips they own; Viewers are read-only (D-27)."""
    if not policy.can_create(request.user):
        raise HttpError(403, "your role cannot create trips")
    try:
        trip = services.create_trip(request.user, _changes(payload))
    except TripError as error:
        _fail(error)
    return Status(201, _TripView(request.user, trip).detail())


# Registered before /trips/{trip_id}, which would otherwise match "bulk".
@router.post(
    "/trips/bulk",
    response={200: TripPageOut, 403: BulkRefusedOut},
    operation_id="bulkEditTrips",
)
def bulk_edit_trips(request, payload: BulkTripsIn):
    """Purpose, visibility, participants and the caller's own tags for many trips. All or
    nothing: if any trip may not take the change, 403 lists every refused trip and nothing is
    written. A trip the caller can't see answers 404, as for one trip."""
    ids = list(dict.fromkeys(payload.trip_ids))
    trips = {t.pk: t for t in policy.visible_trips(request.user).filter(pk__in=ids)}
    missing = [
        pk for pk in ids if pk not in trips or not policy.can_view_trip(request.user, trips[pk])
    ]
    if missing:
        raise HttpError(404, f"trips not found: {missing}")
    try:
        services.bulk_edit(request.user, [trips[pk] for pk in ids], _changes(payload))
    except BulkRefused as error:
        return Status(403, {"detail": error.message, "refused": error.refused})
    except TripError as error:
        _fail(error)
    page = list(policy.visible_trips(request.user).select_related("purpose").filter(pk__in=ids))
    page.sort(key=lambda t: ids.index(t.pk))
    owners = _directory({t.owner_id for t in page})
    tags = _trip_tags(page)
    on_trip = policy.participating_trip_ids(request.user, [t.pk for t in page])
    return {
        "count": len(page),
        "items": [_trip_summary(request.user, t, owners, tags, on_trip) for t in page],
    }


@router.get("/trips/{trip_id}", response=TripDetailOut, operation_id="getTrip")
def get_trip(request, trip_id: int):
    return _TripView(request.user, _trip(request, trip_id)).detail()


@router.patch("/trips/{trip_id}", response=TripDetailOut, operation_id="updateTrip")
def update_trip(request, trip_id: int, payload: TripPatchIn):
    """Trip core (title, dates, purpose, visibility, sharing): the owner, or the Admin."""
    trip = _trip(request, trip_id)
    if not policy.can_edit_trip_core(request.user, trip):
        raise HttpError(403, "only the trip's owner (or the Admin) can edit it")
    try:
        trip = services.update_trip(request.user, trip, _changes(payload))
    except TripError as error:
        _fail(error)
    return _TripView(request.user, trip).detail()


@router.delete("/trips/{trip_id}", response={204: None}, operation_id="deleteTrip")
def delete_trip(request, trip_id: int):
    """Only the owner deletes a trip, with everyone's contributions on it (D-17)."""
    trip = _trip(request, trip_id)
    if not policy.can_delete_trip(request.user, trip):
        raise HttpError(403, "only the trip's owner can delete it")
    try:
        services.delete_trip(trip)
    except TripError as error:
        _fail(error)
    return Status(204, None)


# --- Legs ------------------------------------------------------------------------------------


@router.get("/trips/{trip_id}/legs", response=list[LegOut], operation_id="listLegs")
def list_legs(request, trip_id: int):
    view = _TripView(request.user, _trip(request, trip_id))
    return [view.leg(g) for g in view.legs]


@router.post("/trips/{trip_id}/legs", response={201: LegOut}, operation_id="createLeg")
def create_leg(request, trip_id: int, payload: LegIn):
    """Core editors add core legs; participants (Members) add their own legs, which only they
    edit and which count just them as travelers unless they add others (D-22)."""
    trip = _trip(request, trip_id)
    kind = policy.new_leg_kind(request.user, trip)
    if kind is None:
        raise HttpError(403, "you cannot add legs to this trip")
    try:
        leg = services.create_leg(request.user, trip, kind, _changes(payload))
    except TripError as error:
        _fail(error)
    return Status(201, _TripView(request.user, trip).leg_by_id(leg.pk))


@router.get("/legs/{leg_id}", response=LegOut, operation_id="getLeg")
def get_leg(request, leg_id: int):
    leg = _leg(request, leg_id)
    return _TripView(request.user, leg.trip).leg_by_id(leg.pk)


@router.patch("/legs/{leg_id}", response=LegOut, operation_id="updateLeg")
def update_leg(request, leg_id: int, payload: LegPatchIn):
    leg = _leg(request, leg_id)
    if not policy.can_edit_leg(request.user, leg):
        raise HttpError(403, "you cannot edit this leg")
    try:
        services.update_leg(request.user, leg, _changes(payload))
    except TripError as error:
        _fail(error)
    return _TripView(request.user, leg.trip).leg_by_id(leg.pk)


@router.delete("/legs/{leg_id}", response={204: None}, operation_id="deleteLeg")
def delete_leg(request, leg_id: int):
    leg = _leg(request, leg_id)
    if not policy.can_delete_leg(request.user, leg):
        raise HttpError(403, "you cannot delete this leg")
    try:
        services.delete_leg(leg)
    except TripError as error:
        _fail(error)
    return Status(204, None)


def _set_leg_participation(request, leg: Leg, person: Person, on_leg: bool):
    if not policy.can_set_leg_participation(request.user, leg, person):
        raise HttpError(403, "you cannot change who was on this leg")
    try:
        services.set_leg_participation(request.user, leg, person, on_leg)
    except TripError as error:
        _fail(error)
    return _TripView(request.user, leg.trip).leg_by_id(leg.pk)


@router.put(
    "/legs/{leg_id}/participants/{person_id}",
    response=LegOut,
    operation_id="setLegParticipation",
)
def set_leg_participation(request, leg_id: int, person_id: int, payload: LegParticipationIn):
    """Whether a person was on this leg. Core editors set it for anyone they can see; a
    participant sets it for themselves and people they manage."""
    leg = _leg(request, leg_id)
    return _set_leg_participation(request, leg, _person(request, person_id), payload.on_leg)


@router.put(
    "/legs/{leg_id}/my-participation", response=LegOut, operation_id="setMyLegParticipation"
)
def set_my_leg_participation(request, leg_id: int, payload: LegParticipationIn):
    leg = _leg(request, leg_id)
    if request.user.person_id is None:
        raise HttpError(409, "your account is not linked to a person")
    return _set_leg_participation(
        request, leg, _person(request, request.user.person_id), payload.on_leg
    )


# --- Participants ----------------------------------------------------------------------------


@router.get(
    "/trips/{trip_id}/participants",
    response=list[ParticipantOut],
    operation_id="listParticipants",
)
def list_participants(request, trip_id: int):
    """Everyone on the trip: trip-level participants first, then people only on some legs."""
    return _TripView(request.user, _trip(request, trip_id)).participants()


@router.post(
    "/trips/{trip_id}/participants",
    response={201: ParticipantOut},
    operation_id="addParticipant",
)
def add_participant(request, trip_id: int, payload: ParticipantIn):
    """Core editors add people they can see. On a 'participants' trip this shares the trip
    with that person's account."""
    trip = _trip(request, trip_id)
    # Refuse non-editors before looking the person up, so they learn nothing about it.
    if not policy.can_edit_trip_core(request.user, trip):
        raise HttpError(403, "only the trip's owner (or the Admin) can add participants")
    person = _person(request, payload.person_id)
    if not policy.can_add_participant(request.user, trip, person):
        raise HttpError(403, "you cannot add this person")
    try:
        services.add_participant(request.user, trip, person)
    except TripError as error:
        _fail(error)
    return Status(201, _TripView(request.user, trip).participant(person.pk))


@router.delete(
    "/trips/{trip_id}/participants/{person_id}",
    response={204: None},
    operation_id="removeParticipant",
)
def remove_participant(request, trip_id: int, person_id: int):
    """Takes the person off the trip and off every leg override (D-81)."""
    trip = _trip(request, trip_id)
    if not policy.can_remove_participant(request.user, trip):
        raise HttpError(403, "only the trip's owner (or the Admin) can remove participants")
    person = _person(request, person_id)
    try:
        services.remove_participant(trip, person)
    except TripError as error:
        _fail(error)
    return Status(204, None)


@router.put(
    "/trips/{trip_id}/participants/{person_id}/consent",
    response=ParticipantOut,
    operation_id="setParticipantConsent",
)
def set_participant_consent(request, trip_id: int, person_id: int, payload: ConsentIn):
    """Public consent for a participant's name, notes, photos and legs (§6.6): decided by the
    participant, or for a person without an account by their managing user (D-21)."""
    trip = _trip(request, trip_id)
    person = _person(request, person_id)
    if not policy.can_set_participant_consent(request.user, trip, person):
        raise HttpError(403, "only this participant (or their managing user) decides")
    try:
        services.set_consent(trip, person, payload.public_consent)
    except TripError as error:
        _fail(error)
    return _TripView(request.user, trip).participant(person.pk)


# --- Leg order and bulk edit -----------------------------------------------------------------


@router.post("/trips/{trip_id}/legs/order", response=list[LegOut], operation_id="reorderLegs")
def reorder_legs(request, trip_id: int, payload: LegOrderIn):
    """Put every leg of the trip, contributed ones included, in the given order (core editors)."""
    trip = _trip(request, trip_id)
    if not policy.can_reorder_legs(request.user, trip):
        raise HttpError(403, "only the trip's owner (or the Admin) can reorder its legs")
    try:
        services.reorder_legs(trip, payload.leg_ids)
    except TripError as error:
        _fail(error)
    view = _TripView(request.user, trip)
    return [view.leg(g) for g in view.legs]


# --- Route versions (read-only: saved routes are frozen, rule 5) -------------------------------


def _route_row(route: Route, current_id: int | None, creators: dict[int, dict]) -> dict:
    return {
        **{
            field: getattr(route, field)
            for field in (
                "id",
                "leg_id",
                "version",
                "kind",
                "engine",
                "engine_version",
                "engine_data_date",
                "attribution",
                "produced_at",
                "length_m",
                "note",
                "sources",
            )
        },
        "created_by": creators[route.created_by_id],
        "is_current": route.pk == current_id,
    }


@router.get("/legs/{leg_id}/routes", response=list[RouteOut], operation_id="listLegRoutes")
def list_leg_routes(request, leg_id: int):
    """Every saved version of the leg's route, newest first, without geometry."""
    leg = _leg(request, leg_id)
    routes = list(Route.objects.filter(leg=leg).defer("geom").order_by("-version"))
    creators = _directory({r.created_by_id for r in routes})
    return [_route_row(r, leg.current_route_id, creators) for r in routes]


@router.post(
    "/legs/{leg_id}/routes", response={201: RouteDetailOut}, operation_id="saveProposedRoute"
)
def save_proposed_route(request, leg_id: int, payload: RouteVersionIn):
    """Save the caller's recent proposal for these waypoints as the leg's next frozen version
    (kind `routed`) and make it current. Geometry and provenance come from the server's own
    proposal cache, never from the client; 409 once the proposal is older than 10 minutes."""
    leg = _leg(request, leg_id)
    if not policy.can_save_route_version(request.user, leg):
        raise HttpError(403, "you cannot edit this leg's route")
    waypoints = [(float(lon), float(lat)) for lon, lat in payload.waypoints]
    proposal = routing.cached_proposal(request.user, waypoints)
    if proposal is None:
        raise HttpError(409, "that proposal has expired; propose the route again")
    provenance = proposal["provenance"]
    try:
        route = route_versions.save_route_version(
            request.user,
            leg,
            coordinates=proposal["routes"][0]["geometry"]["coordinates"],
            waypoints=[list(w) for w in waypoints],
            kind=Route.Kind.ROUTED,
            provenance=provenance,
            produced_at=dt.datetime.fromisoformat(provenance["produced_at"]),
            note=payload.note,
            sources=[
                {
                    "source": "proposal",
                    "engine": provenance["engine"],
                    "engine_version": provenance.get("engine_version", ""),
                    "data_date": provenance.get("data_date"),
                    "verified": True,
                    "points": len(proposal["routes"][0]["geometry"]["coordinates"]),
                }
            ],
        )
    except TripError as error:
        _fail(error)
    return Status(201, get_route(request, route.pk))


@router.post(
    "/legs/{leg_id}/routes/edited",
    response={201: RouteDetailOut, 409: ExpiredPiecesOut},
    operation_id="saveEditedRoute",
)
def save_edited_route(request, leg_id: int, payload: EditedRouteIn):
    """Save the drag editor's line as the leg's next frozen version (kind `hand_edited`, or
    `routed` when it is exactly one whole proposal) and make it current. Routed pieces come
    from the caller's own cached proposals and saved versions of this leg; drawn pieces are
    validated and recorded as unverified (D-93). 409 lists proposal pieces that expired, so the
    editor can resend them as drawn pieces."""
    leg = _leg(request, leg_id)
    if not policy.can_save_route_version(request.user, leg):
        raise HttpError(403, "you cannot edit this leg's route")
    try:
        waypoints = [list(route_edits.check_point(w)) for w in payload.waypoints]
        line = route_edits.assemble(
            request.user, leg, [piece.model_dump() for piece in payload.pieces]
        )
        route = route_versions.save_route_version(
            request.user,
            leg,
            coordinates=line.coordinates,
            waypoints=line.proposal_waypoints or waypoints,
            kind=line.kind,
            provenance={
                "engine": line.engine,
                "engine_version": line.engine_version,
                "data_date": line.data_date,
                "attribution": line.attribution,
            },
            produced_at=timezone.now(),
            note=payload.note,
            sources=line.sources,
        )
    except route_edits.ProposalsExpired as error:
        return Status(409, {"detail": error.message, "expired": error.pieces})
    except TripError as error:
        _fail(error)
    return Status(201, get_route(request, route.pk))


def _map_match_row(attempt) -> dict:
    return {
        field: getattr(attempt, field)
        for field in (
            "id",
            "status",
            "reason",
            "trigger",
            "route_id",
            "stats",
            "created_at",
            "finished_at",
        )
    }


def _map_match_state(request, leg: Leg) -> dict:
    latest = map_matching.latest(leg) if policy.is_family(request.user) else None
    can_request = map_matching.ineligible_reason(leg) is None and policy.can_request_map_match(
        request.user, leg
    )
    route = leg.current_route
    return {
        "can_request": can_request,
        "latest": _map_match_row(latest) if latest else None,
        "gps_line_from_other": can_request
        and route is not None
        and route.kind == Route.Kind.GPS
        and not map_matching.own_gps_line(leg, request.user.pk),
    }


@router.get("/legs/{leg_id}/routes/match", response=MapMatchStateOut, operation_id="getLegMapMatch")
def get_leg_map_match(request, leg_id: int):
    """Whether the caller may match this leg to roads, and their newest attempt."""
    return _map_match_state(request, _leg(request, leg_id))


@router.post(
    "/legs/{leg_id}/routes/match",
    response={202: MapMatchStateOut},
    operation_id="matchLegToRoads",
)
def match_leg_to_roads(request, leg_id: int):
    """Match to roads: queue matching the leg's points owner's location history in the
    leg's time to roads with the self-hosted Valhalla. A match saves a new frozen version of
    kind `map_matched` and makes it current (the earlier versions stay, rule 5); a failure
    leaves the route as it was and says why. Only the points owner may ask (403); 422 for
    a leg that isn't drive or bus or lacks times; 409 while a match is queued or when the
    current version is already map-matched."""
    leg = _leg(request, leg_id)
    if not policy.can_request_map_match(request.user, leg):
        raise HttpError(403, "only the person whose location history covers this leg can match it")
    reason = map_matching.ineligible_reason(leg)
    if reason:
        raise HttpError(422, reason)
    if (
        leg.current_route_id
        and leg.current_route is not None
        and leg.current_route.kind == Route.Kind.MAP_MATCHED
    ):
        raise HttpError(409, "the current route is already matched to roads")
    try:
        map_matching.request(request.user, leg)
    except map_matching.AlreadyQueued:
        raise HttpError(409, "a match for this leg is already queued") from None
    return Status(202, _map_match_state(request, leg))


@router.get("/routes/{route_id}", response=RouteDetailOut, operation_id="getRoute")
def get_route(request, route_id: int):
    """One saved version with its geometry (GeoJSON, WGS84) and control points."""
    route = Route.objects.select_related("leg", "leg__trip").filter(pk=route_id).first()
    if route is None or not policy.can_view_trip(request.user, route.leg.trip):
        raise HttpError(404, "route not found")
    return {
        **_route_row(route, route.leg.current_route_id, _directory({route.created_by_id})),
        "waypoints": route.waypoints or [],
        "geometry": json.loads(route.geom.geojson),
    }


# --- Tag definitions and purposes (the caller's own) -----------------------------------------


def _own_tag(request, tag_id: int) -> Tag:
    tag = Tag.objects.filter(pk=tag_id, owner_id=request.user.pk).first()
    if tag is None or not policy.can_edit_tag(request.user, tag):
        raise HttpError(404, "tag not found")
    return tag


def _tag_out(tag: Tag, count: int) -> dict:
    return {"id": tag.pk, "name": tag.name, "color": tag.color, "trip_count": count}


@router.get("/tags", response=list[TagOut], operation_id="listTags")
def list_tags(request):
    """The caller's own tag definitions (other people's tags show only on trips)."""
    tags = list(Tag.objects.filter(owner_id=request.user.pk).order_by("name", "pk"))
    counts: dict[int, int] = {}
    for tag_id in TripTag.objects.filter(tag__in=tags).values_list("tag_id", flat=True):
        counts[tag_id] = counts.get(tag_id, 0) + 1
    tags.sort(key=lambda t: (t.name.lower(), t.pk))
    return [_tag_out(t, counts.get(t.pk, 0)) for t in tags]


@router.post("/tags", response={201: TagOut}, operation_id="createTag")
def create_tag(request, payload: TagIn):
    if not policy.can_create_tag(request.user):
        raise HttpError(403, "your role cannot create tags")
    try:
        tag = services.create_tag(request.user, _changes(payload) | {"name": payload.name})
    except TripError as error:
        _fail(error)
    return Status(201, _tag_out(tag, 0))


@router.patch("/tags/{tag_id}", response=TagOut, operation_id="updateTag")
def update_tag(request, tag_id: int, payload: TagPatchIn):
    tag = _own_tag(request, tag_id)
    try:
        services.update_tag(tag, _changes(payload))
    except TripError as error:
        _fail(error)
    return _tag_out(tag, TripTag.objects.filter(tag=tag).count())


@router.delete("/tags/{tag_id}", response={204: None}, operation_id="deleteTag")
def delete_tag(request, tag_id: int):
    """Deletes the definition and takes it off every trip it is on."""
    tag = _own_tag(request, tag_id)
    try:
        services.delete_row(Tag, tag.pk)
    except TripError as error:
        _fail(error)
    return Status(204, None)


def _purpose_out(purpose: Purpose) -> dict:
    return {
        f: getattr(purpose, f) for f in ("id", "name", "default_visibility", "sort", "archived")
    }


@router.get("/purposes", response=list[PurposeOut], operation_id="listPurposes")
def list_purposes(request):
    """The caller's own purposes (a trip takes only its owner's)."""
    rows = Purpose.objects.filter(owner_id=request.user.pk).order_by("sort", "name", "pk")
    return [_purpose_out(p) for p in rows]


@router.post("/purposes", response={201: PurposeOut}, operation_id="createPurpose")
def create_purpose(request, payload: PurposeIn):
    """A purpose of the caller's own; a name they already use (any case) answers 409."""
    if not policy.can_create_purpose(request.user):
        raise HttpError(403, "your role cannot add purposes")
    data = _changes(payload) | {
        "name": payload.name,
        "default_visibility": payload.default_visibility,
    }
    if payload.sort is None:
        data.pop("sort", None)
    try:
        purpose = services.create_purpose(request.user, data)
    except TripError as error:
        _fail(error)
    return Status(201, _purpose_out(purpose))


@router.patch("/purposes/{purpose_id}", response=PurposeOut, operation_id="updatePurpose")
def update_purpose(request, purpose_id: int, payload: PurposePatchIn):
    """The caller's own purposes only; anyone else's answers 404 (as a missing one)."""
    purpose = Purpose.objects.filter(pk=purpose_id, owner_id=request.user.pk).first()
    if purpose is None:
        raise HttpError(404, "purpose not found")
    if not policy.can_edit_purpose(request.user, purpose):
        raise HttpError(403, "your role cannot change purposes")
    try:
        services.update_purpose(purpose, _changes(payload))
    except TripError as error:
        _fail(error)
    return _purpose_out(purpose)


# --- Tags on a trip --------------------------------------------------------------------------


def _trip_tag_rows(user, trip: Trip) -> list[dict]:
    rows = {(r.tag_id): r for r in TripTag.objects.filter(trip=trip)}
    out = []
    for tag in _trip_tags([trip])[trip.pk]:
        row = rows[tag["id"]]
        row.trip = trip
        out.append({**tag, "can_remove": policy.can_delete_contribution(user, row)})
    return out


@router.get("/trips/{trip_id}/tags", response=list[TripTagDetailOut], operation_id="listTripTags")
def list_trip_tags(request, trip_id: int):
    trip = _trip(request, trip_id)
    return _trip_tag_rows(request.user, trip)


@router.post(
    "/trips/{trip_id}/tags", response={201: list[TripTagDetailOut]}, operation_id="addTripTag"
)
def add_trip_tag(request, trip_id: int, payload: TripTagIn):
    """The owner and participants (Members) put their own tags on a trip; returns its tags."""
    trip = _trip(request, trip_id)
    if not policy.can_contribute(request.user, trip):
        raise HttpError(403, "only the trip's owner and participants can tag it")
    try:
        tag = services.own_tag(request.user, tag_id=payload.tag_id, name=payload.name)
        if not policy.can_tag_trip(request.user, trip, tag):
            raise HttpError(403, "you cannot tag this trip")
        services.tag_trip(request.user, trip, tag)
    except TripError as error:
        _fail(error)
    return Status(201, _trip_tag_rows(request.user, trip))


@router.delete("/trips/{trip_id}/tags/{tag_id}", response={204: None}, operation_id="removeTripTag")
def remove_trip_tag(request, trip_id: int, tag_id: int):
    """Its author while they may still contribute; the trip owner once the author left (Q-16)."""
    trip = _trip(request, trip_id)
    row = TripTag.objects.filter(trip=trip, tag_id=tag_id).first()
    if row is None:
        raise HttpError(404, "the trip has no such tag")
    row.trip = trip
    if not policy.can_delete_contribution(request.user, row):
        raise HttpError(403, "only the person who added this tag can remove it")
    try:
        services.delete_row(TripTag, row.pk)
    except TripError as error:
        _fail(error)
    return Status(204, None)


# --- Stops (core itinerary) ------------------------------------------------------------------


def _stop_for(request, stop_id: int) -> Stop:
    stop = Stop.objects.select_related("trip", "place").filter(pk=stop_id).first()
    if stop is None or not policy.can_view_trip(request.user, stop.trip):
        raise HttpError(404, "stop not found")
    return stop


@router.get("/trips/{trip_id}/stops", response=list[StopOut], operation_id="listStops")
def list_stops(request, trip_id: int):
    trip = _trip(request, trip_id)
    stops = _stops(trip)
    authors = _directory({s.author_id for s in stops})
    can_edit = policy.can_edit_stops(request.user, trip)
    return [_stop(s, authors, can_edit) for s in stops]


@router.post("/trips/{trip_id}/stops", response={201: StopOut}, operation_id="createStop")
def create_stop(request, trip_id: int, payload: StopIn):
    """Lodging, destinations and visits, at a place the caller owns or one already on the trip,
    or a new place (owned by the caller). Core editors only."""
    trip = _trip(request, trip_id)
    if not policy.can_edit_stops(request.user, trip):
        raise HttpError(403, "only the trip's owner (or the Admin) can add stops")
    try:
        stop = services.create_stop(request.user, trip, _changes(payload) | {"kind": payload.kind})
    except TripError as error:
        _fail(error)
    return Status(201, _stop_out(request.user, _stop_for(request, stop.pk)))


@router.patch("/stops/{stop_id}", response=StopOut, operation_id="updateStop")
def update_stop(request, stop_id: int, payload: StopPatchIn):
    stop = _stop_for(request, stop_id)
    if not policy.can_edit_stops(request.user, stop.trip):
        raise HttpError(403, "only the trip's owner (or the Admin) can edit stops")
    try:
        services.update_stop(request.user, stop, _changes(payload))
    except TripError as error:
        _fail(error)
    return _stop_out(request.user, _stop_for(request, stop.pk))


@router.delete("/stops/{stop_id}", response={204: None}, operation_id="deleteStop")
def delete_stop(request, stop_id: int):
    stop = _stop_for(request, stop_id)
    if not policy.can_edit_stops(request.user, stop.trip):
        raise HttpError(403, "only the trip's owner (or the Admin) can delete stops")
    try:
        services.delete_stop(stop)
    except TripError as error:
        _fail(error)
    return Status(204, None)


# --- Contributions: notes, GPS tracks, photo metadata ----------------------------------------


def _contribution(request, model, pk: int, what: str, **filters):
    obj = model.objects.select_related("trip").filter(pk=pk, **filters).first()
    if obj is None or obj.trip is None or not policy.can_view_trip(request.user, obj.trip):
        raise HttpError(404, f"{what} not found")
    return obj


def _contribution_fields(user, obj, authors: dict[int, dict]) -> dict:
    return {
        "id": obj.pk,
        "trip_id": obj.trip_id,
        "author": authors[obj.author_id],
        "public_consent": obj.public_consent,
        "created_at": obj.created_at,
        "can_edit": policy.can_edit_contribution(user, obj),
        "can_delete": policy.can_delete_contribution(user, obj),
    }


def _note(user, note: TripNote, authors: dict[int, dict]) -> dict:
    return {
        **_contribution_fields(user, note, authors),
        "body": note.body,
        "updated_at": note.updated_at,
    }


def _track(user, track: TrackContribution, authors: dict[int, dict]) -> dict:
    return {
        **_contribution_fields(user, track, authors),
        "start_utc": track.time_range.lower,
        "end_utc": track.time_range.upper,
        "route_id": track.route_id,
    }


def _media(user, media: Media, authors: dict[int, dict]) -> dict:
    return {
        **_contribution_fields(user, media, authors),
        **{
            field: getattr(media, field)
            for field in (
                "leg_id",
                "stop_id",
                "source",
                "width",
                "height",
                "captured_at",
                "captured_tz",
                "caption",
                "public_selected",
            )
        },
    }


def _listed(user, trip: Trip, rows: list, present) -> list[dict]:
    authors = _directory({r.author_id for r in rows})
    for row in rows:
        row.trip = trip
    return [present(user, row, authors) for row in rows]


def _one(user, obj, present) -> dict:
    return present(user, obj, _directory({obj.author_id}))


def _refuse_unless(allowed: bool, message: str) -> None:
    if not allowed:
        raise HttpError(403, message)


@router.get("/trips/{trip_id}/notes", response=list[NoteOut], operation_id="listNotes")
def list_notes(request, trip_id: int):
    trip = _trip(request, trip_id)
    rows = list(TripNote.objects.filter(trip=trip).order_by("created_at", "pk"))
    return _listed(request.user, trip, rows, _note)


@router.post("/trips/{trip_id}/notes", response={201: NoteOut}, operation_id="addNote")
def add_note(request, trip_id: int, payload: NoteIn):
    """The owner and participants (Members) add notes; Viewers are read-only (Q-6)."""
    trip = _trip(request, trip_id)
    _refuse_unless(policy.can_contribute(request.user, trip), "you cannot add notes to this trip")
    try:
        note = services.add_note(request.user, trip, payload.model_dump())
    except TripError as error:
        _fail(error)
    return Status(201, _one(request.user, note, _note))


@router.patch("/notes/{note_id}", response=NoteOut, operation_id="updateNote")
def update_note(request, note_id: int, payload: NotePatchIn):
    note = _contribution(request, TripNote, note_id, "note")
    _refuse_unless(policy.can_edit_contribution(request.user, note), "only its author edits it")
    try:
        services.update_note(note, _changes(payload))
    except TripError as error:
        _fail(error)
    return _one(request.user, note, _note)


@router.delete("/notes/{note_id}", response={204: None}, operation_id="deleteNote")
def delete_note(request, note_id: int):
    note = _contribution(request, TripNote, note_id, "note")
    _refuse_unless(policy.can_delete_contribution(request.user, note), "you cannot delete it")
    try:
        services.delete_row(TripNote, note.pk)
    except TripError as error:
        _fail(error)
    return Status(204, None)


@router.get("/trips/{trip_id}/tracks", response=list[TrackOut], operation_id="listTracks")
def list_tracks(request, trip_id: int):
    trip = _trip(request, trip_id)
    rows = list(TrackContribution.objects.filter(trip=trip).order_by("time_range", "pk"))
    return _listed(request.user, trip, rows, _track)


@router.post("/trips/{trip_id}/tracks", response={201: TrackOut}, operation_id="addTrack")
def add_track(request, trip_id: int, payload: TrackIn):
    """Attach a time range of the caller's own location history to the trip (the owner and
    participants). Others see the route built from it, never the raw points."""
    trip = _trip(request, trip_id)
    _refuse_unless(policy.can_contribute(request.user, trip), "you cannot add tracks to this trip")
    try:
        track = services.add_track(request.user, trip, payload.model_dump())
    except TripError as error:
        _fail(error)
    return Status(201, _one(request.user, track, _track))


@router.patch("/tracks/{track_id}", response=TrackOut, operation_id="updateTrack")
def update_track(request, track_id: int, payload: TrackPatchIn):
    track = _contribution(request, TrackContribution, track_id, "track")
    _refuse_unless(policy.can_edit_contribution(request.user, track), "only its author edits it")
    try:
        services.update_track(track, _changes(payload))
    except TripError as error:
        _fail(error)
    return _one(request.user, track, _track)


@router.delete("/tracks/{track_id}", response={204: None}, operation_id="deleteTrack")
def delete_track(request, track_id: int):
    track = _contribution(request, TrackContribution, track_id, "track")
    _refuse_unless(policy.can_delete_contribution(request.user, track), "you cannot delete it")
    try:
        services.delete_row(TrackContribution, track.pk)
    except TripError as error:
        _fail(error)
    return Status(204, None)


@router.get("/trips/{trip_id}/media", response=list[MediaOut], operation_id="listTripMedia")
def list_trip_media(request, trip_id: int):
    """Photo metadata for the trip. The images: `GET /media/{id}/thumb` and `/display`; new
    photos: `POST /trips/{trip_id}/photos/uploads` (T31, D-220)."""
    trip = _trip(request, trip_id)
    rows = list(Media.objects.filter(trip=trip).order_by("captured_at", "created_at", "pk"))
    return _listed(request.user, trip, rows, _media)


@router.patch("/media/{media_id}", response=MediaOut, operation_id="updateMedia")
def update_media(request, media_id: int, payload: MediaPatchIn):
    media = _contribution(request, Media, media_id, "photo", trip__isnull=False)
    _refuse_unless(policy.can_edit_contribution(request.user, media), "only its author edits it")
    try:
        services.update_media(media, _changes(payload))
    except TripError as error:
        _fail(error)
    return _one(request.user, media, _media)


@router.delete("/media/{media_id}", response={204: None}, operation_id="deleteMedia")
def delete_media(request, media_id: int):
    """Removes the photo from the trip; its image files are deleted with it (T31, D-220). A
    cover photo stops being the cover."""
    media = _contribution(request, Media, media_id, "photo", trip__isnull=False)
    _refuse_unless(policy.can_delete_contribution(request.user, media), "you cannot delete it")
    try:
        services.delete_row(Media, media.pk)
    except TripError as error:
        _fail(error)
    return Status(204, None)


# Trip spreadsheet preview, commit and discard (§28.8): their own module, mounted here so the
# trips app keeps one router.
router.add_router("", sheet_api.router)
# The review queue (candidates of every kind, review flags; §11, D-200).
router.add_router("", review_api.router)
