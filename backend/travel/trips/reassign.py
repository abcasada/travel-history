"""The Admin's direct owner change (work-order item 47, D-500; permissions.md §6.3).

Adam's request (2026-12-15): trips he entered for the family (a spreadsheet of a hundred, say)
go to the account of the person they belong to without an offer each has to accept. In the app
the Admin changes the owner of one trip (the trip page) or many (the trip list's bulk bar); on
the server `manage reassign_trips` selects trips by owner, participant and dates. Both end in
`app.reassign_trips_core` (trips 0018), which does what an accepted transfer does: owner,
purpose by name, detection evidence dropped, a pending offer withdrawn, the giver's public
sharing reset by the public triggers (N-2), and one audit row. Everyone else keeps the offer and
accept round of item 35 (`transfers.py`).
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from typing import Any

from django.db import DatabaseError, connection, transaction
from django.db.models import Exists, OuterRef, Q

from travel.accounts.models import Role, User
from travel.core import policy

from .models import LegParticipantOverride, Trip, TripParticipant
from .services import TripError

MAX_TRIPS = 500

_SQL_ERRORS = {
    "42501": 403,  # not allowed (checked again inside)
    "23514": 422,  # the recipient can't own trips, or a trip isn't confirmed
    "22023": 422,  # nothing given
    "P0002": 404,  # a trip that doesn't exist
}


def _call(sql: str, params: list) -> dict:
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


def _refresh_stats(result: dict) -> None:
    """Territory statistics of both sides, by the usual fingerprint path (as an accept does)."""
    if not result["trips"]:
        return
    from travel.stats.tasks import request_refresh

    for owner_id in {result["to_user"], *result["from_users"]}:
        request_refresh(owner_id)


def owners(user) -> list[dict]:
    """Accounts the Admin may give trips to: active Admins and Members, the Admin included (by
    display name; roles are the Admin's to read, D-76)."""
    if not policy.is_admin(user):
        return []
    rows = User.objects.filter(is_active=True, role__in=[Role.ADMIN, Role.MEMBER]).values(
        "id", "display_name", "email", "role", "person_id"
    )
    return sorted(
        (
            {
                "id": r["id"],
                "display_name": r["display_name"] or r["email"],
                "role": r["role"],
                "has_person": r["person_id"] is not None,
                "is_me": r["id"] == user.pk,
            }
            for r in rows
        ),
        key=lambda r: (r["display_name"].casefold(), r["id"]),
    )


def reassign(user, trip_ids: list[int], to_user: int) -> dict:
    """Give trips to `to_user` at once, all or nothing (the Admin; `app.reassign_trips` checks
    the caller again after locking). Trips they already own are left as they are."""
    ids = sorted(set(trip_ids))
    if not ids:
        raise TripError(422, "choose at least one trip")
    if len(ids) > MAX_TRIPS:
        raise TripError(422, f"at most {MAX_TRIPS} at once")
    if not policy.is_admin(user):
        raise TripError(403, "only the Admin changes a trip's owner directly; offer it instead")
    found = {t.pk: t for t in policy.visible_trips(user).filter(pk__in=ids)}
    for trip_id in ids:
        trip = found.get(trip_id)
        if trip is None or not policy.can_view_trip(user, trip):
            raise TripError(404, f"trip {trip_id} not found")
        if not policy.can_reassign_trip(user, trip):
            raise TripError(422, "only confirmed trips change owner")
    target = User.objects.filter(pk=to_user).first()
    if target is None or not policy.can_own_trips(target):
        raise TripError(422, "only an active Admin or Member can own trips")
    with transaction.atomic():
        result = _call("SELECT app.reassign_trips(%s, %s)", [ids, to_user])
        _refresh_stats(result)
    return result


# --- The server command (owner role) ---------------------------------------------------------


@dataclass
class Selection:
    trips: list[int] = field(default_factory=list)
    owner: int | None = None
    participant: int | None = None
    before: dt.date | None = None
    after: dt.date | None = None

    def is_empty(self) -> bool:
        return not (
            self.trips or self.owner or self.participant or self.before or self.after
        )


def account(ref: str) -> User:
    """An account by id or email (the owner role reads every account)."""
    ref = ref.strip()
    found = (
        User.objects.filter(pk=int(ref)).first()
        if ref.isdigit()
        else User.objects.filter(email__iexact=ref).first()
    )
    if found is None:
        raise TripError(404, f"no account {ref!r}")
    return found


def select(selection: Selection) -> list[Trip]:
    """Confirmed trips matching every filter given: ids, current owner, a person on the trip
    (trip-level or added to a leg), starting before / on or after a date."""
    if selection.is_empty():
        raise TripError(422, "choose trips: --trip, --owner, --participant, --before or --after")
    rows = Trip.objects.filter(status=Trip.Status.CONFIRMED)
    if selection.trips:
        rows = rows.filter(pk__in=selection.trips)
    if selection.owner:
        rows = rows.filter(owner_id=selection.owner)
    if selection.participant:
        rows = rows.filter(
            Q(
                Exists(
                    TripParticipant.objects.filter(
                        trip=OuterRef("pk"), person_id=selection.participant
                    )
                )
            )
            | Q(
                Exists(
                    LegParticipantOverride.objects.filter(
                        leg__trip=OuterRef("pk"), person_id=selection.participant, include=True
                    )
                )
            )
        )
    if selection.before:
        rows = rows.filter(start_date__lt=selection.before)
    if selection.after:
        rows = rows.filter(start_date__gte=selection.after)
    return list(rows.select_related("owner").order_by("start_date", "pk"))


def reassign_as_operator(trips: list[Trip], to_user: User) -> dict[str, Any]:
    """The server's change (owner role, no app user): the same core as the Admin's, audited
    with no actor and `via = command`."""
    if not policy.can_own_trips(to_user):
        raise TripError(422, "only an active Admin or Member can own trips")
    with transaction.atomic():
        result = _call(
            "SELECT app.reassign_trips_core(%s, %s, NULL, 'command')",
            [[t.pk for t in trips], to_user.pk],
        )
        _refresh_stats(result)
    return result
