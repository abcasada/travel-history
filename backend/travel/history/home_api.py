"""Home-period endpoints (home-history.md §10.1-§10.2, api.md; work-order item 15, D-160).

A user's own periods (the ones they manage: their own person's, and those of people they added
who have no account) are listed, created, edited, confirmed, rejected and deleted here; other
family members' periods appear only when they share them, read-only (permissions.md §6.3). Row-
level security enforces the same (`home_select`, `home_write`; history 0016).

Home locations are highly sensitive: these views never log them, the public renderer never sees
this table (§6.5), and the place label (`near`) comes from the offline gazetteer (rule 13).
"""

from __future__ import annotations

import copy
import datetime as dt
from typing import Literal

from django.contrib.gis.geos import Point
from django.db import IntegrityError, transaction
from ninja import Field, Query, Router, Schema, Status
from ninja.errors import HttpError

from travel.accounts.models import Person
from travel.core import policy
from travel.core.choices import DatePrecision

from . import home_periods
from .models import HomePeriod

router = Router(tags=["homes"])

# Literals, not the model's enums: Ninja names an enum schema after its class, and `Kind` and
# `Status` are already other models' enums in the OpenAPI schema (D-113).
KindValue = Literal["home", "long_stay"]
StatusValue = Literal["suggested", "confirmed", "rejected"]

Kind = HomePeriod.Kind
PeriodStatus = HomePeriod.Status


class HomePeriodOut(Schema):
    id: int
    person_id: int
    lon: float | None
    lat: float | None
    address: str
    label: str
    near: str = Field(description="offline gazetteer label for the pin, e.g. 'near Wichita, …'")
    valid_from: dt.date | None
    valid_to: dt.date | None = Field(description="null: still current (open-ended)")
    from_precision: str
    to_precision: str
    kind: str
    status: str
    source: str
    overlap_allowed: bool
    shared_with_family: bool
    evidence: dict = Field(description="why detection suggested it; {} on others' periods")
    editable: bool
    created_at: dt.datetime
    updated_at: dt.datetime


class HomePeriodIn(Schema):
    person_id: int | None = Field(None, description="default: the caller's own person")
    lon: float | None = Field(None, ge=-180, le=180)
    lat: float | None = Field(None, ge=-90, le=90)
    address: str = Field("", max_length=300)
    label: str = Field("", max_length=100)
    valid_from: dt.date | None = None
    valid_to: dt.date | None = None
    from_precision: DatePrecision = DatePrecision.DAY
    to_precision: DatePrecision = DatePrecision.DAY
    kind: KindValue = "home"
    overlap_allowed: bool = False
    shared_with_family: bool = False


class HomePeriodPatch(Schema):
    """Only the fields sent change. `status`: `confirmed` confirms a suggestion (or a rejected
    one); `rejected` rejects a detected one. Any edit of a suggestion confirms it."""

    status: Literal["confirmed", "rejected"] | None = None
    lon: float | None = Field(None, ge=-180, le=180)
    lat: float | None = Field(None, ge=-90, le=90)
    address: str | None = Field(None, max_length=300)
    label: str | None = Field(None, max_length=100)
    valid_from: dt.date | None = None
    valid_to: dt.date | None = None
    from_precision: DatePrecision | None = None
    to_precision: DatePrecision | None = None
    kind: KindValue | None = None
    overlap_allowed: bool | None = None
    shared_with_family: bool | None = None


class ConflictOut(Schema):
    id: int
    valid_from: dt.date | None
    valid_to: dt.date | None


class ConflictsOut(Schema):
    detail: str
    conflicts: list[ConflictOut]


class GapOut(Schema):
    after_id: int
    before_id: int
    start: dt.date
    end: dt.date
    days: int


class OverlapOut(Schema):
    first_id: int
    second_id: int
    start: dt.date | None
    end: dt.date | None


class ValidationOut(Schema):
    person_id: int | None
    gaps: list[GapOut]
    overlaps: list[OverlapOut]
    current_ids: list[int] = Field(description="open-ended confirmed homes")


class DetectOut(Schema):
    queued: bool


class HomePeriodListParams(Schema):
    person: int | None = None
    status: list[StatusValue] = Field(
        default_factory=lambda: ["suggested", "confirmed"],  # type: ignore[arg-type,return-value]
        description="repeat for any of; default suggested and confirmed",
    )
    kind: KindValue | None = None
    include_shared: bool = Field(False, description="add other members' family-shared periods")


def _near(period: HomePeriod) -> str:
    if period.point is None:
        return ""
    from travel.geo.reverse import reverse_geocode

    try:
        return reverse_geocode(period.point.x, period.point.y).label
    except Exception:  # noqa: BLE001 (a missing gazetteer must not break the list)
        return ""


def _out(request, period: HomePeriod) -> dict:
    editable = policy.can_edit_home_period(request.user, period)
    return {
        "id": period.pk,
        "person_id": period.person_id,
        "lon": period.point.x if period.point else None,
        "lat": period.point.y if period.point else None,
        "address": period.address,
        "label": period.label,
        "near": _near(period),
        "valid_from": period.valid_from,
        "valid_to": period.valid_to,
        "from_precision": period.from_precision,
        "to_precision": period.to_precision,
        "kind": period.kind,
        "status": period.status,
        "source": period.source,
        "overlap_allowed": period.overlap_allowed,
        "shared_with_family": period.shared_with_family,
        "evidence": period.evidence if editable else {},
        "editable": editable,
        "created_at": period.created_at,
        "updated_at": period.updated_at,
    }


def _require_family(request) -> None:
    if not policy.is_family(request.user):
        raise HttpError(403, "no access")


def _own(request):
    return HomePeriod.objects.filter(managed_by_id=request.user.pk)


def _get(request, period_id: int) -> HomePeriod:
    period = HomePeriod.objects.filter(pk=period_id).first()
    if period is None or not policy.can_view_home_period(request.user, period):
        raise HttpError(404, "not found")
    if not policy.can_edit_home_period(request.user, period):
        raise HttpError(403, "only its managing member can change a home period")
    return period


def _check(period: HomePeriod) -> Status | None:
    """§10.2 validation of a confirmed period about to be saved: a place, ordered dates, and no
    overlap with another confirmed period of the same person and kind (unless both allow it).
    Gaps are reported by GET /home-periods/validation, not refused."""
    if period.point is None and not period.address.strip():
        raise HttpError(422, "a home period needs a map pin or an address")
    if period.valid_from and period.valid_to and period.valid_to < period.valid_from:
        raise HttpError(422, "valid_to is before valid_from")
    others = list(
        HomePeriod.objects.filter(
            person_id=period.person_id,
            managed_by_id=period.managed_by_id,
            status=PeriodStatus.CONFIRMED,
        )
    )
    found = home_periods.conflicts(period, others)
    if found:
        return Status(
            409,
            {
                "detail": "overlaps another confirmed period (allow overlap on both to keep both)",
                "conflicts": [
                    {"id": o.pk, "valid_from": o.valid_from, "valid_to": o.valid_to}
                    for o, _ in found
                ],
            },
        )
    return None


def _queue_coverage(request, before: HomePeriod | None, after: HomePeriod | None) -> None:
    """A change to the caller's own confirmed homes can move days' coverage zones (D-140)."""
    if not policy.can_access_raw_history(request.user, request.user.pk):
        return
    days = home_periods.coverage_range(before, after, request.user.person_id)
    if days is None:
        return
    from .tasks import refresh_coverage_range

    refresh_coverage_range.defer(
        owner_id=request.user.pk,
        first=days[0].isoformat() if days[0] else None,
        last=days[1].isoformat() if days[1] else None,
    )


def _queue_detection(request, before: HomePeriod | None, after: HomePeriod | None) -> None:
    """A change to the caller's own confirmed homes or long stays moves what trip detection
    measures from (D-200): detect again over the days it touches."""
    if not policy.can_detect_trips(request.user):
        return
    days = home_periods.detection_range(before, after, request.user.person_id)
    if days is None:
        return
    from .tasks import queue_trip_detection

    queue_trip_detection(request.user.pk, *days)


def _point(lon: float | None, lat: float | None) -> Point | None:
    if (lon is None) != (lat is None):
        raise HttpError(422, "send lon and lat together")
    return None if lon is None else Point(lon, lat, srid=4326)


def _save(period: HomePeriod) -> None:
    try:
        with transaction.atomic():
            period.save()
    except IntegrityError as exc:
        raise HttpError(422, "the period is not valid") from exc


@router.get("/home-periods", response=list[HomePeriodOut], operation_id="listHomePeriods")
def list_home_periods(request, params: Query[HomePeriodListParams]):
    """The caller's own periods (all the people they manage), oldest first; with
    `include_shared`, other members' family-shared ones too (read-only)."""
    _require_family(request)
    rows = HomePeriod.objects.all() if params.include_shared else _own(request)
    rows = rows.filter(status__in=params.status)
    if params.person is not None:
        rows = rows.filter(person_id=params.person)
    if params.kind is not None:
        rows = rows.filter(kind=params.kind)
    rows = rows.order_by("person_id", "valid_from", "id")
    return [_out(request, p) for p in rows if policy.can_view_home_period(request.user, p)]


@router.get(
    "/home-periods/suggestions",
    response=list[HomePeriodOut],
    operation_id="listHomeSuggestions",
)
def list_home_suggestions(request, person: int | None = None):
    """The caller's open suggestions (detected, not yet confirmed or rejected), oldest first."""
    _require_family(request)
    rows = _own(request).filter(status=PeriodStatus.SUGGESTED)
    if person is not None:
        rows = rows.filter(person_id=person)
    return [_out(request, p) for p in rows.order_by("person_id", "valid_from", "id")]


@router.get("/home-periods/validation", response=ValidationOut, operation_id="validateHomePeriods")
def validate_home_periods(request, person: int | None = None):
    """Gaps and disallowed overlaps among one person's confirmed periods (default: the
    caller's own person)."""
    _require_family(request)
    person_id = person if person is not None else request.user.person_id
    if person_id is None:
        return {"person_id": None, "gaps": [], "overlaps": [], "current_ids": []}
    rows = list(_own(request).filter(person_id=person_id, status=PeriodStatus.CONFIRMED))
    report = home_periods.report(rows, person_id)
    return {
        "person_id": person_id,
        "gaps": [{**g.__dict__, "days": g.days} for g in report.gaps],
        "overlaps": [o.__dict__ for o in report.overlaps],
        "current_ids": report.current_ids,
    }


@router.post("/home-periods/detect", response={202: DetectOut}, operation_id="detectHomePeriods")
def detect_home_periods(request):
    """Queue a detection run over the caller's raw history (it also runs nightly and after
    each import); `queued` is false when one is already waiting."""
    if not policy.can_detect_home_periods(request.user):
        raise HttpError(403, "your role has no raw history")
    from .tasks import queue_home_detection

    return Status(202, {"queued": queue_home_detection(request.user.pk)})


@router.post(
    "/home-periods",
    response={201: HomePeriodOut, 409: ConflictsOut},
    operation_id="createHomePeriod",
)
def create_home_period(request, payload: HomePeriodIn):
    """Enter a period by hand (a map pin and/or an address, with dates): confirmed at once."""
    person_id = payload.person_id or request.user.person_id
    if person_id is None:
        raise HttpError(409, "your account is not linked to a person")
    person = Person.objects.filter(pk=person_id).first()
    if person is None or not policy.can_create_home_period(request.user, person):
        raise HttpError(403, "you can add home periods only for people you manage")
    period = HomePeriod(
        person_id=person_id,
        managed_by_id=request.user.pk,
        point=_point(payload.lon, payload.lat),
        address=payload.address.strip(),
        label=payload.label.strip(),
        valid_from=payload.valid_from,
        valid_to=payload.valid_to,
        from_precision=payload.from_precision,
        to_precision=payload.to_precision,
        kind=payload.kind,
        status=PeriodStatus.CONFIRMED,
        source=HomePeriod.Source.MANUAL,
        overlap_allowed=payload.overlap_allowed,
        shared_with_family=payload.shared_with_family,
    )
    refused = _check(period)
    if refused is not None:
        return refused
    _save(period)
    _queue_coverage(request, None, period)
    _queue_detection(request, None, period)
    return Status(201, _out(request, period))


@router.patch(
    "/home-periods/{period_id}",
    response={200: HomePeriodOut, 409: ConflictsOut},
    operation_id="updateHomePeriod",
)
def update_home_period(request, period_id: int, payload: HomePeriodPatch):
    """Edit, confirm or reject. A rejected suggestion is remembered and not suggested again
    unchanged; it can still be confirmed later. Manual periods are deleted, not rejected."""
    period = _get(request, period_id)
    before = copy.copy(period)
    fields = payload.model_dump(exclude_unset=True)
    status = fields.pop("status", None)
    if status == PeriodStatus.REJECTED:
        if fields:
            raise HttpError(422, "rejecting takes no other changes")
        if period.source == HomePeriod.Source.MANUAL:
            raise HttpError(422, "a period entered by hand is deleted, not rejected")
        period.status = PeriodStatus.REJECTED
        _save(period)
        _queue_coverage(request, before, period)
        _queue_detection(request, before, period)
        return _out(request, period)
    if period.status == PeriodStatus.REJECTED and status != PeriodStatus.CONFIRMED:
        raise HttpError(409, "confirm a rejected suggestion to change it")
    if "lon" in fields or "lat" in fields:
        period.point = _point(fields.pop("lon", None), fields.pop("lat", None))
    for name in ("address", "label"):
        if name in fields:
            fields[name] = (fields[name] or "").strip()
    for name in ("from_precision", "to_precision", "kind", "overlap_allowed", "shared_with_family"):
        if name in fields and fields[name] is None:
            raise HttpError(422, f"{name} can't be null")
    for name, value in fields.items():
        setattr(period, name, value)
    # Confirming, or editing a suggestion: the user's word from now on (rule 7).
    period.status = PeriodStatus.CONFIRMED
    refused = _check(period)
    if refused is not None:
        return refused
    _save(period)
    _queue_coverage(request, before, period)
    _queue_detection(request, before, period)
    return _out(request, period)


@router.delete("/home-periods/{period_id}", response={204: None}, operation_id="deleteHomePeriod")
def delete_home_period(request, period_id: int):
    """Delete a period. A deleted suggestion can come back on the next detection run; reject
    it to stop that."""
    period = _get(request, period_id)
    before = copy.copy(period)
    period.delete()
    _queue_coverage(request, before, None)
    _queue_detection(request, before, None)
    return Status(204, None)
