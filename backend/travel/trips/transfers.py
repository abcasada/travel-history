"""Transfers: offering trips and vehicles to another account (work-order item 35, T36, D-360;
phases.md 8.4, permissions.md §6.3).

An offer names one trip or vehicle and one recipient; a bulk offer from the trip list is one
batch of offers made together. The recipient accepts or declines each (or a whole batch), the
offerer may withdraw, and an offer expires after `OFFER_DAYS`. Making and accepting offers are
one SECURITY DEFINER function each (`app.offer_transfers`, `app.accept_transfer_offers`; trips
migration 0015), which check the caller inside after locking the rows; declining and
withdrawing are plain updates under row-level security that a guard trigger limits to those
changes. Policy functions (`can_offer_trip`, `can_offer_vehicle`, …) answer the same questions
first, so the API can say 404 / 403 / 409 / 422 precisely.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from travel.accounts.models import User, UserDirectory
from travel.core import policy
from travel.vehicles.models import Vehicle

from .models import TransferOffer, Trip
from .services import TripError

OFFER_DAYS = 30

_SQL_ERRORS = {
    "42501": 403,  # not allowed (the caller's rights, checked again inside)
    "23514": 422,  # a rule about the objects or the recipient
    "22023": 422,  # nothing to offer, a bad date
    "55006": 409,  # already offered / a merge is refused while offered
    "55000": 409,  # answered, withdrawn, expired, or no longer the offerer's to give
}


def _call(sql: str, params: list) -> Any:
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(sql, params)
            value = cursor.fetchone()[0]
    except DatabaseError as error:
        cause = error.__cause__
        state = getattr(cause, "sqlstate", "")
        if state in _SQL_ERRORS:
            primary = getattr(getattr(cause, "diag", None), "message_primary", None)
            raise TripError(_SQL_ERRORS[state], primary or "not allowed") from None
        raise
    return json.loads(value) if isinstance(value, str) else value


def status_of(offer: TransferOffer, now: dt.datetime | None = None) -> str:
    """The status to show: a pending offer past its date is expired (marked lazily)."""
    now = now or timezone.now()
    if offer.status == TransferOffer.Status.PENDING and offer.expires_at <= now:
        return TransferOffer.Status.EXPIRED
    return offer.status


def is_open(offer: TransferOffer, now: dt.datetime | None = None) -> bool:
    return status_of(offer, now) == TransferOffer.Status.PENDING


# --- Who can receive --------------------------------------------------------------------------


def recipients(user) -> list[dict]:
    """Active Admins and Members other than the caller, by display name: the people an offer
    may name (`app.transfer_recipient_ids`; Viewers can't receive)."""
    if not policy.is_family(user):
        return []
    with connection.cursor() as cursor:
        cursor.execute("SELECT app.transfer_recipient_ids()")
        ids = [row[0] for row in cursor.fetchall()]
    rows = UserDirectory.objects.filter(pk__in=ids).values("id", "display_name", "person_id")
    return sorted(
        ({**r, "has_person": r["person_id"] is not None} for r in rows),
        key=lambda r: (r["display_name"].casefold(), r["id"]),
    )


# --- Offering ---------------------------------------------------------------------------------


@dataclass
class OfferRequest:
    to_user: int
    trips: list[int]
    vehicles: list[int]


def _visible_trip(user, trip_id: int) -> Trip:
    trip = policy.visible_trips(user).filter(pk=trip_id).first()
    if trip is None or not policy.can_view_trip(user, trip):
        raise TripError(404, f"trip {trip_id} not found")
    return trip


def _visible_vehicle(user, vehicle_id: int) -> Vehicle:
    vehicle = Vehicle.objects.filter(pk=vehicle_id).first()
    if vehicle is None or not policy.can_view_vehicle(user, vehicle):
        raise TripError(404, f"vehicle {vehicle_id} not found")
    return vehicle


def offer(user, request: OfferRequest) -> tuple[str, list[TransferOffer]]:
    """Offer trips and vehicles to one account, all or nothing; returns the batch id and its
    offers. The recipient is told by email (after commit, by the worker)."""
    trip_ids = sorted(set(request.trips))
    vehicle_ids = sorted(set(request.vehicles))
    if not trip_ids and not vehicle_ids:
        raise TripError(422, "choose at least one trip or vehicle")
    if len(trip_ids) + len(vehicle_ids) > 500:
        raise TripError(422, "at most 500 at once")
    for trip_id in trip_ids:
        trip = _visible_trip(user, trip_id)
        if not policy.can_offer_trip(user, trip):
            if trip.owner_id != user.pk:
                raise TripError(403, "only a trip's owner offers it")
            raise TripError(422, "only confirmed trips can be offered")
    for vehicle_id in vehicle_ids:
        vehicle = _visible_vehicle(user, vehicle_id)
        if not policy.can_offer_vehicle(user, vehicle):
            if vehicle.merged_into_id is not None:
                raise TripError(422, "that vehicle was merged into another")
            raise TripError(403, "only a vehicle's managing user offers it")
    if request.to_user == user.pk:
        raise TripError(422, "you can't offer something to yourself")
    if request.to_user not in {r["id"] for r in recipients(user)}:
        raise TripError(422, "only an active Admin or Member other than you can receive it")
    expires = timezone.now() + dt.timedelta(days=OFFER_DAYS)
    with transaction.atomic():
        batch = _call(
            "SELECT app.offer_transfers(%s, %s, %s, %s)",
            [request.to_user, trip_ids, vehicle_ids, expires],
        )
        offers = list(TransferOffer.objects.filter(batch=batch).order_by("kind", "object_id"))
        from .tasks import notify_transfer_offer

        notify_transfer_offer.defer(batch=str(batch), to_user=request.to_user)
    return str(batch), offers


# --- Answering -------------------------------------------------------------------------------


def _offers(user, ids: list[int]) -> list[TransferOffer]:
    """The offers among `ids` the caller can see (RLS: offerer or recipient), all of them or
    404."""
    wanted = sorted(set(ids))
    if not wanted:
        raise TripError(422, "choose at least one offer")
    found = list(TransferOffer.objects.filter(pk__in=wanted).order_by("pk"))
    found = [o for o in found if policy.can_view_transfer_offer(user, o)]
    if len(found) != len(wanted):
        raise TripError(404, "offer not found")
    return found


def accept(user, ids: list[int]) -> dict:
    """Accept offers made to the caller, all or nothing, in one transaction
    (`app.accept_transfer_offers`): each trip's owner (each vehicle's manager) becomes the
    caller. Statistics are refreshed for both sides by the usual fingerprint path."""
    offers = _offers(user, ids)
    for o in offers:
        if not policy.can_decide_transfer_offer(user, o):
            if o.to_user_id != user.pk:
                raise TripError(403, "only the recipient accepts an offer")
            raise TripError(403, "Viewers can't receive trips or vehicles")
        if not is_open(o):
            raise TripError(409, f"that offer is {status_of(o)}")
    with transaction.atomic():
        result = _call("SELECT app.accept_transfer_offers(%s)", [[o.pk for o in offers]])
        if result["trips"]:
            from travel.stats.tasks import request_refresh

            for owner_id in {user.pk, *result["from_users"]}:
                request_refresh(owner_id)
    return result


def _answer(user, ids: list[int], status: str) -> list[TransferOffer]:
    offers = _offers(user, ids)
    handlers: dict[str, Callable[[Any, Any], bool]] = {
        TransferOffer.Status.DECLINED: policy.can_decline_transfer_offer,
        TransferOffer.Status.WITHDRAWN: policy.can_withdraw_transfer_offer,
    }
    allowed = handlers[status]
    for o in offers:
        if not allowed(user, o):
            who = "recipient declines" if status == "declined" else "offerer withdraws"
            raise TripError(403, f"only the {who} an offer")
        if o.status != TransferOffer.Status.PENDING:
            raise TripError(409, f"that offer is {o.status}")
    with transaction.atomic():
        locked = list(
            TransferOffer.objects.select_for_update().filter(pk__in=[o.pk for o in offers])
        )
        if any(o.status != TransferOffer.Status.PENDING for o in locked):
            raise TripError(409, "that offer was already answered or withdrawn")
        try:
            with transaction.atomic():
                TransferOffer.objects.filter(pk__in=[o.pk for o in locked]).update(status=status)
        except DatabaseError:
            raise TripError(403, "not allowed") from None
    return list(TransferOffer.objects.filter(pk__in=[o.pk for o in offers]).order_by("pk"))


def decline(user, ids: list[int]) -> list[TransferOffer]:
    return _answer(user, ids, TransferOffer.Status.DECLINED)


def withdraw(user, ids: list[int]) -> list[TransferOffer]:
    return _answer(user, ids, TransferOffer.Status.WITHDRAWN)


# --- Listing ---------------------------------------------------------------------------------


def listed(user, *, limit: int = 200) -> list[TransferOffer]:
    """The caller's offers, made and received (RLS keeps them to those), newest first; every
    open one, then the latest answered ones up to `limit`."""
    if not policy.is_family(user):
        return []
    rows = TransferOffer.objects.order_by("-created_at", "-pk")
    pending = [o for o in rows.filter(status=TransferOffer.Status.PENDING)]
    others = list(rows.exclude(status=TransferOffer.Status.PENDING)[:limit])
    merged = sorted(pending + others, key=lambda o: (o.created_at, o.pk), reverse=True)
    return [o for o in merged if policy.can_view_transfer_offer(user, o)]


def names(user_ids) -> dict[int, dict]:
    rows = UserDirectory.objects.filter(pk__in=set(user_ids)).values("id", "display_name")
    found = {row["id"]: row for row in rows}
    return {uid: found.get(uid, {"id": uid, "display_name": ""}) for uid in user_ids}


# --- Notifications ---------------------------------------------------------------------------


def offer_message(to_user: int, batch: str):
    """What the recipient is told: how many of what, and where to answer; no title, name or
    place (the email passes through a hosted provider, rule 13). Run as the recipient."""
    from travel.accounts import notify

    offers = [
        o for o in TransferOffer.objects.filter(batch=batch, to_user_id=to_user) if is_open(o)
    ]
    if not offers:
        return None
    trips = sum(1 for o in offers if o.kind == TransferOffer.Kind.TRIP)
    vehicles = len(offers) - trips
    parts = []
    if trips:
        parts.append(f"{trips} trip{'s' if trips != 1 else ''}")
    if vehicles:
        parts.append(f"{vehicles} vehicle{'s' if vehicles != 1 else ''}")
    what = " and ".join(parts)
    return notify.Message(
        subject=f"Travel History: you've been offered {what}",
        body=(
            f"Someone in your family offered you {what} in Travel History. "
            f"Open Transfers to accept or decline (the offer lasts {OFFER_DAYS} days)."
        ),
        path="/app/transfers",
    )


def notify_recipient(batch: str, to_user: int) -> bool:
    from travel.accounts import notify
    from travel.core.rls import rls_context

    with rls_context(to_user):
        if not User.objects.filter(pk=to_user, is_active=True).exists():
            return False
        message = offer_message(to_user, batch)
        if message is None:
            return False
        return any(notify.notify_user(to_user, message).values())
