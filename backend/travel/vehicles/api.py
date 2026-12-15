"""Vehicles API (api.md §17 "People, vehicles"; data-model.md §5.4; work-order item 23, D-240).

A vehicle the caller can't see answers 404 (hidden and missing alike), a visible one they may
not change 403. Plate and VIN go only to the managing user. Other people appear by display name
only.
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum
from typing import NoReturn

from django.http import HttpRequest
from ninja import Field, Query, Router, Schema, Status
from ninja.errors import HttpError

from travel.core import policy

from . import services
from .models import Vehicle, VehicleOwnership
from .services import Period, VehicleError

router = Router(tags=["vehicles"])

OutsideOwnerKind = StrEnum(  # type: ignore[misc]  # functional StrEnum
    "OutsideOwnerKind", [(v.upper(), v) for v in VehicleOwnership.OutsideOwnerKind.values]
)


# --- Schemas ---------------------------------------------------------------------------------


class OwnerPersonRef(Schema):
    id: int
    display_name: str
    nickname: str = ""


class OwnershipOut(Schema):
    owner_person: OwnerPersonRef | None = Field(description="a family person, else null")
    outside_owner_name: str = Field(description="a rental company, friend, dealer…; else ''")
    outside_owner_kind: str
    valid_from: dt.date | None = Field(description="null: since before the records")
    valid_to: dt.date | None = Field(
        description="the day it changed hands (exclusive); null: still owned"
    )


class OwnershipIn(Schema):
    owner_person_id: int | None = Field(None, description="a person the caller can see")
    outside_owner_name: str = Field("", max_length=150)
    outside_owner_kind: OutsideOwnerKind | None = None
    valid_from: dt.date | None = None
    valid_to: dt.date | None = Field(None, description="exclusive: the next owner's first day")


class VehicleOut(Schema):
    id: int
    label: str = Field(description="nickname, else year make model")
    nickname: str
    year: int | None
    make: str
    model: str
    trim: str
    color: str
    hidden: bool = Field(description="only its managing user and creator see it")
    is_rental: bool
    current_owner: str = Field(description="who owns it today (or last), by name")
    can_edit: bool = Field(description="the caller may edit, change owners and merge")
    manages: bool = Field(description="the caller is its managing user (sees plate and VIN)")


class VehicleDetailOut(VehicleOut):
    can_delete: bool = Field(description="the managing user; refused while legs use it")
    merged_into: int | None = Field(description="merged into this vehicle; open that one")
    ownership: list[OwnershipOut]
    plate: str | None = Field(description="only for the managing user")
    plate_last4: str | None = Field(description="only for the managing user")
    vin: str | None = Field(description="only for the managing user")


class VehicleIn(Schema):
    nickname: str = Field("", max_length=100)
    year: int | None = None
    make: str = Field("", max_length=64)
    model: str = Field("", max_length=64)
    trim: str = Field("", max_length=64)
    color: str = Field("", max_length=32)
    hidden: bool = False
    is_rental: bool = False
    plate: str = Field("", max_length=16)
    plate_last4: str = Field("", max_length=4, description="when only the end is known")
    vin: str = Field("", max_length=17)
    ownership: list[OwnershipIn] | None = Field(
        None, max_length=50, description="default: the caller's own person, open-ended"
    )


class VehiclePatchIn(Schema):
    """Only the fields sent are changed. Plate and VIN only by the managing user."""

    nickname: str | None = Field(None, max_length=100)
    year: int | None = None
    make: str | None = Field(None, max_length=64)
    model: str | None = Field(None, max_length=64)
    trim: str | None = Field(None, max_length=64)
    color: str | None = Field(None, max_length=32)
    hidden: bool | None = None
    is_rental: bool | None = None
    plate: str | None = Field(None, max_length=16)
    plate_last4: str | None = Field(None, max_length=4)
    vin: str | None = Field(None, max_length=17)


class OwnershipReplaceIn(Schema):
    periods: list[OwnershipIn] = Field(min_length=1, max_length=50)


class VehicleMergeIn(Schema):
    source_id: int = Field(description="the duplicate; it keeps `merged_into`")
    target_id: int = Field(description="the vehicle that stays")
    use_source_ownership: bool = Field(
        False, description="replace the target's ownership history with the source's"
    )


class RentalIn(Schema):
    company: str = Field(min_length=1, max_length=150)
    nickname: str = Field("", max_length=100)
    year: int | None = None
    make: str = Field("", max_length=64)
    model: str = Field("", max_length=64)
    color: str = Field("", max_length=32)
    valid_from: dt.date | None = Field(None, description="pick-up day")
    valid_to: dt.date | None = Field(None, description="return day (exclusive)")


class MatchIn(Schema):
    year: int | None = None
    make: str = Field("", max_length=64)
    model: str = Field("", max_length=64)
    nickname: str = Field("", max_length=100)
    plate_last4: str = Field("", max_length=8, description="tested against each candidate")


class VehicleMatchOut(Schema):
    vehicle: VehicleOut
    plate_matches: bool | None = Field(
        description="null: no plate given; false also when no plate is on record"
    )


# --- Presenters ------------------------------------------------------------------------------


def _fail(error: VehicleError) -> NoReturn:
    raise HttpError(error.status, error.message)


def _owner_name(period: VehicleOwnership | None) -> str:
    if period is None:
        return ""
    if period.owner_person_id is not None:
        return period.owner_person.display_name  # type: ignore[union-attr]  # id is set
    return period.outside_owner_name


def _summary(user, vehicle: Vehicle, periods: list[VehicleOwnership] | None = None) -> dict:
    periods = services.history(vehicle) if periods is None else periods
    manager = policy.vehicle_manager_id(vehicle)
    return {
        "id": vehicle.pk,
        "label": str(vehicle),
        "nickname": vehicle.nickname,
        "year": vehicle.year,
        "make": vehicle.make,
        "model": vehicle.model,
        "trim": vehicle.trim,
        "color": vehicle.color,
        "hidden": vehicle.hidden,
        "is_rental": vehicle.is_rental,
        "current_owner": _owner_name(services.current_period(periods)),
        "can_edit": policy.can_manage_vehicle(user, vehicle),
        "manages": policy.is_family(user) and manager == user.pk,
    }


def _detail(user, vehicle: Vehicle) -> dict:
    periods = services.history(vehicle)
    private = services.private_of(user, vehicle)
    manages = policy.can_view_vehicle_private(user, vehicle)
    return {
        **_summary(user, vehicle, periods),
        "can_delete": policy.can_delete_vehicle(user, vehicle),
        "merged_into": vehicle.merged_into_id,
        "ownership": [
            {
                "owner_person": (
                    {
                        "id": p.owner_person_id,
                        "display_name": p.owner_person.display_name,  # type: ignore[union-attr]
                        "nickname": p.owner_person.nickname,  # type: ignore[union-attr]
                    }
                    if p.owner_person_id
                    else None
                ),
                "outside_owner_name": p.outside_owner_name,
                "outside_owner_kind": p.outside_owner_kind,
                "valid_from": p.valid_from,
                "valid_to": p.valid_to,
            }
            for p in periods
        ],
        "plate": (private.plate if private else "") if manages else None,
        "plate_last4": (private.plate_last4 if private else "") if manages else None,
        "vin": (private.vin if private else "") if manages else None,
    }


def _periods(rows: list[OwnershipIn]) -> list[Period]:
    return [
        Period(
            owner_person_id=r.owner_person_id,
            outside_owner_name=r.outside_owner_name.strip(),
            outside_owner_kind=r.outside_owner_kind.value if r.outside_owner_kind else "",
            valid_from=r.valid_from,
            valid_to=r.valid_to,
        )
        for r in rows
    ]


def _visible(request: HttpRequest, vehicle_id: int) -> Vehicle:
    try:
        return services.visible(request.user, vehicle_id)
    except VehicleError as error:
        _fail(error)


# --- Endpoints -------------------------------------------------------------------------------


@router.get("/vehicles", response=list[VehicleOut], operation_id="listVehicles")
def list_vehicles(request):
    """Vehicles the caller can see (hidden ones only by their managing user and creator),
    without merged duplicates."""
    return [_summary(request.user, v) for v in services.listed(request.user)]


@router.get("/vehicles/match", response=list[VehicleMatchOut], operation_id="matchVehicles")
def match_vehicles(request, params: Query[MatchIn]):
    """ "Is it this one?": visible vehicles like the one described (make, model or nickname
    needed), best first. With `plate_last4`, each answers only whether its plate ends that
    way; a guess is tested against these candidates only, 20 guesses a day (429 after)."""
    try:
        rows = services.match(request.user, **params.model_dump())
    except VehicleError as error:
        _fail(error)
    return [
        {"vehicle": _summary(request.user, r["vehicle"]), "plate_matches": r["plate_matches"]}
        for r in rows
    ]


@router.post("/vehicles", response={201: VehicleDetailOut}, operation_id="createVehicle")
def create_vehicle(request, payload: VehicleIn):
    """Admins and Members. A family member recorded as the current owner manages it."""
    data = payload.model_dump(exclude={"ownership"})
    periods = _periods(payload.ownership) if payload.ownership is not None else None
    try:
        vehicle = services.create(request.user, data, periods)
    except VehicleError as error:
        _fail(error)
    return Status(201, _detail(request.user, vehicle))


@router.post(
    "/vehicles/quick-rental", response={201: VehicleDetailOut}, operation_id="createRental"
)
def create_rental(request, payload: RentalIn):
    """A rental in one step: owned by the company for the dates given."""
    data = payload.model_dump(exclude={"company", "valid_from", "valid_to"})
    try:
        vehicle = services.quick_rental(
            request.user, payload.company, data, payload.valid_from, payload.valid_to
        )
    except VehicleError as error:
        _fail(error)
    return Status(201, _detail(request.user, vehicle))


@router.post("/vehicles/merge", response=VehicleDetailOut, operation_id="mergeVehicles")
def merge_vehicles(request, payload: VehicleMergeIn):
    """Fold a duplicate into the vehicle that stays: every leg naming it moves (whoever's trip
    it is), it keeps `merged_into`, and the audit log records the merge. Both vehicles must be
    the caller's to manage."""
    source = _visible(request, payload.source_id)
    target = _visible(request, payload.target_id)
    try:
        target = services.merge(request.user, source, target, payload.use_source_ownership)
    except VehicleError as error:
        _fail(error)
    return _detail(request.user, target)


@router.get("/vehicles/{vehicle_id}", response=VehicleDetailOut, operation_id="getVehicle")
def get_vehicle(request, vehicle_id: int):
    return _detail(request.user, _visible(request, vehicle_id))


@router.patch("/vehicles/{vehicle_id}", response=VehicleDetailOut, operation_id="updateVehicle")
def update_vehicle(request, vehicle_id: int, payload: VehiclePatchIn):
    vehicle = _visible(request, vehicle_id)
    try:
        services.update(request.user, vehicle, payload.model_dump(exclude_unset=True))
    except VehicleError as error:
        _fail(error)
    return _detail(request.user, vehicle)


@router.delete("/vehicles/{vehicle_id}", response={204: None}, operation_id="deleteVehicle")
def delete_vehicle(request, vehicle_id: int):
    """Only while no leg names it (409: merge or hide it instead)."""
    vehicle = _visible(request, vehicle_id)
    try:
        services.delete(request.user, vehicle)
    except VehicleError as error:
        _fail(error)
    return Status(204, None)


@router.put(
    "/vehicles/{vehicle_id}/ownership",
    response=VehicleDetailOut,
    operation_id="replaceVehicleOwnership",
)
def replace_ownership(request, vehicle_id: int, payload: OwnershipReplaceIn):
    """The whole history at once: exactly one owner at any time from the first period on (no
    overlap, no gap; the database checks it too). Recording a family member as today's owner
    hands the vehicle to them: from then on they manage it."""
    vehicle = _visible(request, vehicle_id)
    try:
        services.replace_ownership(request.user, vehicle, _periods(payload.periods))
    except VehicleError as error:
        _fail(error)
    vehicle.refresh_from_db()
    return _detail(request.user, vehicle)
