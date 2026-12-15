"""Transfers API (work-order item 35, T36, D-360; api.md "Transfers"): offer trips and vehicles
to another account, see offers made and received, accept, decline, withdraw.

Permission rules are `travel.core.policy` (`can_offer_trip`, `can_offer_vehicle`,
`can_decide_transfer_offer`, …) and again in PostgreSQL (`app.offer_transfers` and
`app.accept_transfer_offers` check the caller inside; offers are readable by their two accounts
only). A trip or vehicle the caller can't see answers 404, one they may not offer 403.
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from django.http import HttpRequest
from ninja import Field, Router, Schema
from ninja.errors import HttpError

from travel.core import policy

from . import reassign, transfers
from .api import UserRef
from .models import TransferOffer
from .services import TripError

router = Router(tags=["transfers"])


class TransferRecipientOut(Schema):
    id: int
    display_name: str
    has_person: bool = Field(
        description="linked to a person: needed to receive a vehicle whose owner today has an "
        "account (they become its owner from the day they accept)"
    )


class TransferSummaryOut(Schema):
    """What the offerer chose to show: a trip's title and dates, or a vehicle's name."""

    title: str | None = None
    start_date: dt.date | None = None
    end_date: dt.date | None = None
    name: str | None = None


class TransferOfferOut(Schema):
    id: int
    batch: str
    kind: Literal["trip", "vehicle", "home_period"]
    object_id: int
    summary: TransferSummaryOut
    from_user: UserRef
    to_user: UserRef
    incoming: bool = Field(description="made to the caller (else made by them)")
    status: Literal["pending", "accepted", "declined", "withdrawn", "expired"]
    created_at: dt.datetime
    expires_at: dt.datetime
    decided_at: dt.datetime | None
    can_accept: bool
    can_decline: bool
    can_withdraw: bool


class TransfersOut(Schema):
    incoming: list[TransferOfferOut]
    outgoing: list[TransferOfferOut]
    can_receive: bool = Field(description="the caller may accept offers (Admins and Members)")


class TransferOfferIn(Schema):
    to_user: int
    trips: list[int] = Field(default_factory=list, max_length=500)
    vehicles: list[int] = Field(default_factory=list, max_length=500)


class TransferBatchOut(Schema):
    batch: str
    offers: list[TransferOfferOut]


class TransferIdsIn(Schema):
    ids: list[int] = Field(min_length=1, max_length=500)


class TransferAcceptOut(Schema):
    trips: list[int]
    vehicles: list[int]
    offers: list[TransferOfferOut]


def _out(user, offers: list[TransferOffer]) -> list[dict]:
    users = transfers.names({u for o in offers for u in (o.from_user_id, o.to_user_id)})
    result = []
    for o in offers:
        status = transfers.status_of(o)
        open_ = status == TransferOffer.Status.PENDING
        result.append(
            {
                "id": o.pk,
                "batch": str(o.batch),
                "kind": o.kind,
                "object_id": o.object_id,
                "summary": o.summary or {},
                "from_user": users[o.from_user_id],
                "to_user": users[o.to_user_id],
                "incoming": o.to_user_id == user.pk,
                "status": status,
                "created_at": o.created_at,
                "expires_at": o.expires_at,
                "decided_at": o.decided_at,
                "can_accept": open_ and policy.can_decide_transfer_offer(user, o),
                "can_decline": open_ and policy.can_decline_transfer_offer(user, o),
                "can_withdraw": open_ and policy.can_withdraw_transfer_offer(user, o),
            }
        )
    return result


def _fail(error: TripError):
    raise HttpError(error.status, error.message)


def _family(request: HttpRequest) -> None:
    if not policy.is_family(request.user):
        raise HttpError(403, "not allowed")


@router.get("/transfers", response=TransfersOut, operation_id="listTransfers")
def list_transfers(request):
    """Offers made to the caller and by them: every open one and the latest answered ones."""
    _family(request)
    user = request.user
    offers = _out(user, transfers.listed(user))
    return {
        "incoming": [o for o in offers if o["incoming"]],
        "outgoing": [o for o in offers if not o["incoming"]],
        "can_receive": policy.can_receive_transfers(user),
    }


@router.get(
    "/transfers/recipients",
    response=list[TransferRecipientOut],
    operation_id="listTransferRecipients",
)
def list_recipients(request):
    """Who an offer may name: active Admins and Members other than the caller."""
    _family(request)
    return transfers.recipients(request.user)


@router.post("/transfers", response=TransferBatchOut, operation_id="offerTransfer")
def offer_transfer(request, payload: TransferOfferIn):
    """Offer trips (one, or many from the trip list) and vehicles to one account, all or
    nothing. Viewers may offer the trips they own (frozen until transferred)."""
    _family(request)
    try:
        batch, offers = transfers.offer(
            request.user,
            transfers.OfferRequest(payload.to_user, payload.trips, payload.vehicles),
        )
    except TripError as error:
        _fail(error)
    return {"batch": batch, "offers": _out(request.user, offers)}


@router.post("/transfers/accept", response=TransferAcceptOut, operation_id="acceptTransfers")
def accept_transfers(request, payload: TransferIdsIn):
    """Accept offers made to the caller, all or nothing: they become each trip's owner (each
    vehicle's managing user)."""
    _family(request)
    try:
        result = transfers.accept(request.user, payload.ids)
    except TripError as error:
        _fail(error)
    offers = list(TransferOffer.objects.filter(pk__in=payload.ids).order_by("pk"))
    return {
        "trips": result["trips"],
        "vehicles": result["vehicles"],
        "offers": _out(request.user, offers),
    }


@router.post("/transfers/decline", response=list[TransferOfferOut], operation_id="declineTransfers")
def decline_transfers(request, payload: TransferIdsIn):
    _family(request)
    try:
        offers = transfers.decline(request.user, payload.ids)
    except TripError as error:
        _fail(error)
    return _out(request.user, offers)


@router.post(
    "/transfers/withdraw", response=list[TransferOfferOut], operation_id="withdrawTransfers"
)
def withdraw_transfers(request, payload: TransferIdsIn):
    _family(request)
    try:
        offers = transfers.withdraw(request.user, payload.ids)
    except TripError as error:
        _fail(error)
    return _out(request.user, offers)


# --- The Admin's direct owner change (item 47, D-500) -----------------------------------------


class ReassignOwnerOut(Schema):
    id: int
    display_name: str
    role: Literal["admin", "member"]
    has_person: bool = Field(description="linked to a person (can be put on trips)")
    is_me: bool


class ReassignIn(Schema):
    trips: list[int] = Field(min_length=1, max_length=500)
    to_user: int


class ReassignOut(Schema):
    trips: list[int] = Field(description="trips whose owner changed")
    unchanged: list[int] = Field(description="trips the account already owned")
    to_user: UserRef
    offers_withdrawn: list[int] = Field(description="pending transfer offers of those trips")


@router.get(
    "/transfers/reassign/owners",
    response=list[ReassignOwnerOut],
    operation_id="listReassignOwners",
)
def list_reassign_owners(request):
    """Who the Admin may give trips to: active Admins and Members (the Admin included)."""
    if not policy.is_admin(request.user):
        raise HttpError(403, "only the Admin changes a trip's owner directly")
    return reassign.owners(request.user)


@router.post("/transfers/reassign", response=ReassignOut, operation_id="reassignTrips")
def reassign_trips(request, payload: ReassignIn):
    """The Admin changes the owner of trips at once, without an offer, all or nothing: what an
    accepted transfer does (purpose by name, detection evidence dropped, the giver's public
    sharing reset), audited. Others offer their trips instead (`POST /transfers`)."""
    _family(request)
    try:
        result = reassign.reassign(request.user, payload.trips, payload.to_user)
    except TripError as error:
        _fail(error)
    return {
        "trips": result["trips"],
        "unchanged": result["unchanged"],
        "to_user": transfers.names([payload.to_user])[payload.to_user],
        "offers_withdrawn": result["offers_withdrawn"],
    }
