"""Vehicles: create, edit, ownership history, "is it this one?", merge, rental quick-add
(data-model.md §5.4, phases.md 4.4, work-order item 23, D-240).

Every write runs as the caller under row-level security, and every rule is checked twice: here
through `travel.core.policy`, and in the database (RLS, the exclusion constraint against
overlapping owners, the deferred triggers against gaps, and the SECURITY DEFINER functions of
migration 0003 for the steps RLS can't express row by row).
"""

from __future__ import annotations

import datetime as dt
import itertools
import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.models import F

from travel.core import policy, ratelimit
from travel.core.ratelimit import Rate

from .models import Vehicle, VehicleOwnership, VehiclePrivate

# "Is it this one?" guesses per user and day. A plate's last four characters are often digits
# (10,000 values): at this rate guessing one would take years, while adding a vehicle needs a
# guess or two.
PLATE_CHECK_RATE = Rate(limit=20, period=86_400)
MATCH_LIMIT = 10
_PLATE_CHARS = re.compile(r"[^A-Z0-9]")
# The deferred constraint triggers of migration 0002 (no gap, no owner-less vehicle).
_CONTINUITY = "ownership_continuous, vehicle_has_owner"


class VehicleError(Exception):
    """A refused or invalid request, with the HTTP status the API should answer."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def invalid(message: str) -> VehicleError:
    return VehicleError(422, message)


@contextmanager
def guarded_write() -> Iterator[None]:
    """Run a write in a savepoint, check the deferred ownership triggers before leaving it, and
    turn a database refusal into a VehicleError."""
    try:
        with transaction.atomic():
            yield
            with connection.cursor() as cursor:
                cursor.execute(f"SET CONSTRAINTS {_CONTINUITY} IMMEDIATE")
                cursor.execute(f"SET CONSTRAINTS {_CONTINUITY} DEFERRED")
    except IntegrityError as error:
        state = getattr(error.__cause__, "sqlstate", "")
        if state == "23P01":  # exclusion constraint
            raise invalid("two owners at the same time: the periods overlap") from None
        if state == "23001":
            raise VehicleError(409, "this vehicle is used on legs: merge or hide it") from None
        if state == "23514" and "gap" in str(error):
            raise invalid("the ownership history has a gap") from None
        if state == "23514" and "no owner" in str(error):
            raise invalid("a vehicle needs at least one owner") from None
        if state == "23514" and "transfer offer" in str(error):
            raise invalid(
                "someone with an account becomes the owner only by accepting a transfer offer: "
                "offer them the vehicle instead (D-360)"
            ) from None
        raise invalid("the data breaks a database rule") from None
    except DatabaseError as error:
        state = getattr(error.__cause__, "sqlstate", "")
        if state == "42501":  # RLS or a guard
            raise VehicleError(403, "not allowed") from None
        if state == "55006":  # a transfer offer waits for an answer (D-360)
            raise VehicleError(
                409, "a transfer of one of these vehicles is waiting for an answer"
            ) from None
        if state == "23001":
            raise VehicleError(409, "this vehicle is used on legs: merge or hide it") from None
        raise


# --- Reading ---------------------------------------------------------------------------------


def visible(user, vehicle_id: int) -> Vehicle:
    """A vehicle the user can see, or 404 (RLS hides the row; the policy agrees)."""
    vehicle = Vehicle.objects.filter(pk=vehicle_id).first()
    if vehicle is None or not policy.can_view_vehicle(user, vehicle):
        raise VehicleError(404, "vehicle not found")
    return vehicle


def managed(user, vehicle_id: int) -> Vehicle:
    vehicle = visible(user, vehicle_id)
    if not policy.can_manage_vehicle(user, vehicle):
        raise VehicleError(403, "only the vehicle's managing user can change it")
    return vehicle


def listed(user) -> list[Vehicle]:
    """Vehicles the user can see that weren't merged into another, own first, then by name."""
    vehicles = [
        v
        for v in Vehicle.objects.filter(merged_into__isnull=True).order_by("pk")
        if policy.can_view_vehicle(user, v)
    ]
    return sorted(vehicles, key=lambda v: str(v).casefold())


def final_ids(vehicle_ids) -> dict[int, int]:
    """Each id mapped to the vehicle it was merged into, following chains, among the rows the
    caller can see (a merge also repoints earlier merges, so chains are short)."""
    ids = {int(i) for i in vehicle_ids if i is not None}
    parents: dict[int, int | None] = {}
    todo = set(ids)
    while todo:
        rows = Vehicle.objects.filter(pk__in=todo).values_list("pk", "merged_into_id")
        found = dict(rows)
        parents.update({pk: found.get(pk) for pk in todo})
        todo = {p for p in found.values() if p is not None and p not in parents}
    result = {}
    for pk in ids:
        seen, current = {pk}, pk
        while parents.get(current) is not None and parents[current] not in seen:
            current = parents[current]
            seen.add(current)
        result[pk] = current
    return result


def usable(user, vehicle_id: int | None) -> Vehicle | None:
    """The vehicle a leg should name: a merged vehicle's survivor. Missing, hidden and merged
    into a hidden one all get the same answer."""
    if vehicle_id is None:
        return None
    vehicle = Vehicle.objects.filter(pk=vehicle_id).first()
    if vehicle is not None and vehicle.merged_into_id is not None:
        vehicle = Vehicle.objects.filter(pk=final_ids([vehicle.pk])[vehicle.pk]).first()
    if vehicle is None or not policy.can_use_vehicle(user, vehicle):
        raise invalid("unknown vehicle")
    return vehicle


def private_of(user, vehicle: Vehicle) -> VehiclePrivate | None:
    if not policy.can_view_vehicle_private(user, vehicle):
        return None
    return VehiclePrivate.objects.filter(vehicle=vehicle).first()


def history(vehicle: Vehicle) -> list[VehicleOwnership]:
    return list(
        vehicle.ownerships.select_related("owner_person").order_by(
            F("valid_from").asc(nulls_first=True)
        )
    )


def current_period(periods: list[VehicleOwnership], on: dt.date | None = None):
    on = on or dt.date.today()
    for p in periods:
        if (p.valid_from is None or p.valid_from <= on) and (p.valid_to is None or p.valid_to > on):
            return p
    return periods[-1] if periods else None


# --- Ownership periods -----------------------------------------------------------------------


@dataclass(frozen=True)
class Period:
    owner_person_id: int | None
    outside_owner_name: str
    outside_owner_kind: str
    valid_from: dt.date | None
    valid_to: dt.date | None

    def as_json(self) -> dict:
        return {
            "owner_person_id": self.owner_person_id,
            "outside_owner_name": self.outside_owner_name,
            "outside_owner_kind": self.outside_owner_kind,
            "valid_from": self.valid_from.isoformat() if self.valid_from else None,
            "valid_to": self.valid_to.isoformat() if self.valid_to else None,
        }


def check_periods(periods: list[Period]) -> list[Period]:
    """Exactly one owner at any time, from the first period on: sorted, no overlap, no gap.
    The database refuses the same (exclusion constraint, deferred triggers); this gives the
    user a message that says which rule."""
    if not periods:
        raise invalid("a vehicle needs at least one owner")
    for p in periods:
        if (p.owner_person_id is None) == (not p.outside_owner_name):
            raise invalid("each period has either a person or an outside owner, not both")
        if p.owner_person_id is not None and p.outside_owner_kind:
            raise invalid("an outside owner's kind goes only with an outside owner")
        if p.outside_owner_kind and p.outside_owner_kind not in VehicleOwnership.OutsideOwnerKind:
            raise invalid("unknown outside owner kind")
        if p.valid_from and p.valid_to and p.valid_to <= p.valid_from:
            raise invalid("a period ends after it starts")
    ordered = sorted(periods, key=lambda p: (p.valid_from is not None, p.valid_from or dt.date.min))
    for earlier, later in itertools.pairwise(ordered):
        if earlier.valid_to is None or later.valid_from is None:
            raise invalid("two owners at the same time: the periods overlap")
        if earlier.valid_to > later.valid_from:
            raise invalid("two owners at the same time: the periods overlap")
        if earlier.valid_to < later.valid_from:
            raise invalid("the ownership history has a gap")
    return ordered


def _write_periods(vehicle: Vehicle, periods: list[Period]) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT app.replace_vehicle_ownership(%s, %s::jsonb)",
            [vehicle.pk, json.dumps([p.as_json() for p in periods])],
        )


def replace_ownership(user, vehicle: Vehicle, periods: list[Period]) -> None:
    """Replace the whole history at once (the managing user may change with it: a family
    member recorded as the current owner manages the vehicle from then on, §5.4)."""
    if not policy.can_manage_vehicle(user, vehicle):
        raise VehicleError(403, "only the vehicle's managing user can change its owners")
    ordered = check_periods(periods)
    _check_people(user, ordered)
    with guarded_write():
        _write_periods(vehicle, ordered)


def _check_people(user, periods: list[Period]) -> None:
    from travel.accounts.models import Person

    ids = {p.owner_person_id for p in periods if p.owner_person_id is not None}
    people = {p.pk: p for p in Person.objects.filter(pk__in=ids)}
    for pk in ids:
        if pk not in people or not policy.can_view_person(user, people[pk]):
            raise invalid("unknown person")  # hidden: same answer as missing


# --- Plate and VIN ---------------------------------------------------------------------------


def normalize_plate(plate: str) -> tuple[str, str]:
    """The plate as typed (trimmed, upper case) and its last four letters or digits."""
    plate = plate.strip().upper()
    return plate, _PLATE_CHARS.sub("", plate)[-4:]


def normalize_last4(value: str) -> str:
    return _PLATE_CHARS.sub("", value.strip().upper())[-4:]


def _set_private(vehicle: Vehicle, changes: dict) -> None:
    row = VehiclePrivate.objects.filter(vehicle=vehicle).first() or VehiclePrivate(vehicle=vehicle)
    if "plate" in changes:
        row.plate, row.plate_last4 = normalize_plate(changes["plate"] or "")
    if "plate_last4" in changes and not row.plate:
        row.plate_last4 = normalize_last4(changes["plate_last4"] or "")
    if "vin" in changes:
        row.vin = (changes["vin"] or "").strip().upper()
    row.save()


# --- Writes ----------------------------------------------------------------------------------

VEHICLE_FIELDS = ("nickname", "year", "make", "model", "trim", "color", "hidden", "is_rental")
PRIVATE_FIELDS = ("plate", "plate_last4", "vin")


def _apply_fields(vehicle: Vehicle, data: dict) -> None:
    for field in VEHICLE_FIELDS:
        if field in data:
            value = data[field]
            if field in ("hidden", "is_rental"):
                if value is None:
                    raise invalid(f"{field} cannot be null")
                setattr(vehicle, field, bool(value))
            elif field == "year":
                if value is not None and not 1885 <= value <= dt.date.today().year + 2:
                    raise invalid("year is out of range")
                vehicle.year = value
            else:
                setattr(vehicle, field, (value or "").strip())


def create(user, data: dict, periods: list[Period] | None) -> Vehicle:
    """A new vehicle. Without periods, the caller's own person owns it from an open start."""
    if not policy.can_create_vehicle(user):
        raise VehicleError(403, "your role cannot add vehicles")
    if periods is None:
        if user.person_id is None:
            raise invalid("say who owns the vehicle (your account has no person yet)")
        periods = [Period(user.person_id, "", "", None, None)]
    ordered = check_periods(periods)
    _check_people(user, ordered)
    vehicle = Vehicle(created_by=user)
    _apply_fields(vehicle, data)
    with guarded_write():
        vehicle.save()
        # Plate and VIN before the owners: a family member recorded as the owner manages the
        # vehicle from then on, and only the managing user writes its private row.
        if any(data.get(f) for f in PRIVATE_FIELDS):
            _set_private(vehicle, {f: data[f] for f in PRIVATE_FIELDS if f in data})
        _write_periods(vehicle, ordered)
    return vehicle


def update(user, vehicle: Vehicle, data: dict) -> Vehicle:
    if not policy.can_manage_vehicle(user, vehicle):
        raise VehicleError(403, "only the vehicle's managing user can change it")
    if vehicle.merged_into_id is not None:
        raise VehicleError(409, "this vehicle was merged into another; edit that one")
    private = {f: data[f] for f in PRIVATE_FIELDS if f in data}
    if private and not policy.can_view_vehicle_private(user, vehicle):
        raise VehicleError(403, "only the vehicle's managing user sets its plate and VIN")
    _apply_fields(vehicle, data)
    with guarded_write():
        vehicle.save()
        if private:
            _set_private(vehicle, private)
    return vehicle


def delete(user, vehicle: Vehicle) -> None:
    """Only an unused vehicle (no leg names it, nothing was merged into it): otherwise the
    foreign keys would clear other people's legs. The database refuses it too."""
    if not policy.can_delete_vehicle(user, vehicle):
        raise VehicleError(403, "only the vehicle's managing user can delete it")
    with guarded_write():
        vehicle.delete()


def merge(user, source: Vehicle, target: Vehicle, use_source_ownership: bool) -> Vehicle:
    """Fold the duplicate `source` into `target` (see migration 0003): its legs, earlier merges
    and, if asked, its ownership history move to the target; it keeps `merged_into`."""
    if not policy.can_merge_vehicles(user, source, target):
        raise VehicleError(403, "only the managing user of both vehicles can merge them")
    if source.pk == target.pk:
        raise invalid("a vehicle can't be merged into itself")
    if source.merged_into_id is not None or target.merged_into_id is not None:
        raise VehicleError(409, "that vehicle was already merged")
    with guarded_write():
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT app.merge_vehicle(%s, %s, %s)",
                [source.pk, target.pk, use_source_ownership],
            )
    target.refresh_from_db()
    return target


def quick_rental(user, company: str, data: dict, start, end) -> Vehicle:
    """A rental in one step: owned by the rental company for the dates given."""
    company = company.strip()
    if not company:
        raise invalid("company is required")
    fields = {**data, "is_rental": True}
    if not (fields.get("nickname") or "").strip():
        label = " ".join(str(fields.get(k) or "").strip() for k in ("make", "model")).strip()
        fields["nickname"] = f"{company} rental" + (f" ({label})" if label else "")
    period = Period(None, company[:150], VehicleOwnership.OutsideOwnerKind.RENTAL, start, end)
    return create(user, fields, [period])


# --- "Is it this one?" -----------------------------------------------------------------------


def match(user, year=None, make="", model="", nickname="", plate_last4="") -> list[dict]:
    """Vehicles the caller can see that look like the one described, best first, each with
    whether its plate ends in `plate_last4`. A guess is tested only against these candidates,
    never looked up, and at most PLATE_CHECK_RATE times a day (one per request)."""
    make, model, nickname = make.strip(), model.strip(), nickname.strip()
    if not (make or model or nickname):
        raise invalid("describe the vehicle: make, model or nickname")
    guess = normalize_last4(plate_last4 or "")
    if plate_last4 and not guess:
        raise invalid("plate_last4 needs letters or digits")
    scored = []
    for v in listed(user):
        score = 0
        if make and v.make.casefold() == make.casefold():
            score += 2
        if model and v.model.casefold() == model.casefold():
            score += 2
        if nickname and nickname.casefold() in v.nickname.casefold():
            score += 2
        if year and v.year == year:
            score += 1
        if score >= 2:
            scored.append((score, v))
    scored.sort(key=lambda item: (-item[0], str(item[1]).casefold()))
    candidates = [v for _, v in scored[:MATCH_LIMIT]]
    matches: dict[int, bool | None] = {v.pk: None for v in candidates}
    if guess and not policy.can_create(user):
        raise VehicleError(403, "your role cannot check plates")
    candidates = [v for v in candidates if not guess or policy.can_check_vehicle_plate(user, v)]
    matches = {v.pk: None for v in candidates}
    if guess and candidates:
        ratelimit.enforce("vehicle-plate-check", str(user.pk), PLATE_CHECK_RATE)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT id, app.vehicle_plate_matches(id, %s) FROM unnest(%s::bigint[]) AS id",
                [guess, [v.pk for v in candidates]],
            )
            matches.update(dict(cursor.fetchall()))
    return [{"vehicle": v, "plate_matches": matches[v.pk]} for v in candidates]
