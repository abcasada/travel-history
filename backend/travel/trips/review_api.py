"""The review queue's API (trip-detection.md §11, api.md §17 "Review queue"; work-order item 18
for item 19's keyboard queue; D-200).

Every kind of candidate (detected from history, grouped from flights, merged) is listed and
reviewed here with one set of actions: confirm (confirms and locks), reject (never proposed
again), split after a leg, and merge two candidates. Candidates are their owner's alone until
confirmed: others get 404 (row-level security hides the rows; `policy.can_review_candidate`
agrees), Viewers 403 (they have no raw history to guess from). Review flags ("the source of
this trip changed", rule 7) are listed and resolved by the trip's owner.

`evidence` comes from the owner's raw history (counts and distances, never coordinates) and is
only ever shown to them.
"""

from __future__ import annotations

import datetime as dt

from django.utils import timezone
from ninja import Field, Query, Router, Schema, Status
from ninja.errors import HttpError

from travel.core import policy

from . import candidates
from .models import Leg, ReviewFlag, Stop, Trip, TripDetection
from .services import TripError
from .sheet import apply as sheet_apply
from .sheet.api import SheetDiffOut
from .sheet.commit import Selection

router = Router(tags=["review"])

MAX_CANDIDATES = 500


class ReviewLegOut(Schema):
    id: int
    sequence: int
    mode: str
    start_utc: dt.datetime | None
    end_utc: dt.datetime | None
    start_tz: str
    end_tz: str
    time_precision: str
    origin: str = Field(description="the origin stop's place name, else the airport code")
    destination: str
    distance_m: float | None
    route_kind: str | None = Field(description="kind of the current route version, if any")
    flight_number: str
    airline_name: str | None
    record_id: int | None = Field(description="the flight record this leg stands for")
    timeline_segments: int = Field(description="Timeline segments this leg was built from")


class ReviewStopOut(Schema):
    id: int
    kind: str
    name: str
    arrive_utc: dt.datetime | None
    depart_utc: dt.datetime | None
    tz: str
    leg_id: int | None = Field(description="the leg it lies on (a short stop inside a leg)")


class DetectionOut(Schema):
    kind: str = Field(description="overnight or day")
    start_utc: dt.datetime
    end_utc: dt.datetime
    evidence: dict = Field(
        description="nights away / inferred / unknown, max_distance_km, hours, start and end "
        "(home, gap, …), home_changed, legs from Timeline or points, counts"
    )


class SuggestedTripOut(Schema):
    id: int
    title: str
    start_date: dt.date
    end_date: dt.date


class CandidateOut(Schema):
    id: int
    title: str
    status: str
    source: str
    start_date: dt.date
    end_date: dt.date
    date_precision: str
    created_at: dt.datetime
    needs_review: bool
    detection: DetectionOut | None = Field(description="what trip detection saw; null otherwise")
    legs: list[ReviewLegOut]
    stops: list[ReviewStopOut]
    previous_id: int | None = Field(description="the candidate before it (merge target)")
    next_id: int | None = Field(description="the candidate after it")
    suggested_for: list[SuggestedTripOut] = Field(
        description="confirmed trips of the caller's it overlaps: its legs and stops can be "
        "added to one (POST …/attach) instead of confirming it as a trip of its own"
    )


class CandidateListParams(Schema):
    source: list[str] | None = Field(
        None, description="detected, flight_import, merged, … (repeat; default all)"
    )
    limit: int = Field(200, ge=1, le=MAX_CANDIDATES)


class ReviewSplitIn(Schema):
    after_leg_id: int = Field(description="the last leg that stays; later legs form a new one")
    title: str = Field("", max_length=200, description="the new candidate's title (optional)")


class MergeIn(Schema):
    ids: list[int] = Field(min_length=2, max_length=2, description="two candidates to merge")


class AttachIn(Schema):
    trip_id: int = Field(description="one of the candidate's suggested_for trips")


class AttachOut(Schema):
    trip_id: int
    legs_added: int
    stops_added: int


class QueuedOut(Schema):
    queued: bool


class FlagOut(Schema):
    id: int
    trip_id: int
    trip_title: str
    trip_status: str
    reason: str
    details: dict
    created_at: dt.datetime
    resolved_at: dt.datetime | None


def _fail(error: TripError):
    raise HttpError(error.status, error.message)


def _require_reviewer(request) -> None:
    if not policy.can_import(request.user):
        raise HttpError(403, "your role has no raw history to review")


def _candidate(request, trip_id: int) -> Trip:
    """A candidate the caller may review, or 404 (RLS hides others' candidates; the policy
    agrees for anything else, confirmed trips included)."""
    trip = Trip.objects.select_related("purpose").filter(pk=trip_id).first()
    if trip is None or not policy.can_review_candidate(request.user, trip):
        raise HttpError(404, "candidate not found")
    return trip


def _code(airport) -> str:
    return (airport.iata_code or airport.ident) if airport else ""


def rows(trips: list[Trip], owner_id: int) -> list[dict]:
    from travel.flights.models import FlightLink

    ids = [t.pk for t in trips]
    legs = list(
        Leg.objects.filter(trip_id__in=ids)
        .select_related(
            "origin_airport",
            "destination_airport",
            "airline",
            "current_route",
            "origin_stop__place",
            "destination_stop__place",
        )
        .order_by("trip_id", "sequence", "pk")
    )
    records = dict(
        FlightLink.objects.filter(owner_id=owner_id, leg_id__in=[g.pk for g in legs]).values_list(
            "leg_id", "record_id"
        )
    )
    stops = list(
        Stop.objects.filter(trip_id__in=ids)
        .select_related("place")
        .order_by("trip_id", "arrive_utc", "pk")
    )
    detections = {
        d.trip_id: d for d in TripDetection.objects.filter(owner_id=owner_id, trip_id__in=ids)
    }
    neighbours = list(
        Trip.objects.filter(owner_id=owner_id, status=Trip.Status.CANDIDATE)
        .order_by("start_date", "pk")
        .values_list("pk", flat=True)
    )
    position = {pk: k for k, pk in enumerate(neighbours)}
    host_ids = {
        int(pk)
        for det in detections.values()
        for pk in (det.evidence or {}).get("suggested_for", [])
    }
    hosts = {
        t.pk: t
        for t in Trip.objects.filter(
            pk__in=host_ids, owner_id=owner_id, status=Trip.Status.CONFIRMED
        )
    }
    by_trip_legs: dict[int, list[dict]] = {pk: [] for pk in ids}
    for leg in legs:
        by_trip_legs[leg.trip_id].append(
            {
                "id": leg.pk,
                "sequence": leg.sequence,
                "mode": leg.mode,
                "start_utc": leg.start_utc,
                "end_utc": leg.end_utc,
                "start_tz": leg.start_tz,
                "end_tz": leg.end_tz,
                "time_precision": leg.time_precision,
                "origin": (leg.origin_stop.place.name if leg.origin_stop else "")
                or _code(leg.origin_airport)
                or leg.origin_label,
                "destination": (leg.destination_stop.place.name if leg.destination_stop else "")
                or _code(leg.destination_airport)
                or leg.destination_label,
                "distance_m": leg.distance_m,
                "route_kind": leg.current_route.kind if leg.current_route else None,
                "flight_number": leg.flight_number,
                "airline_name": leg.airline.name if leg.airline else None,
                "record_id": records.get(leg.pk),
                "timeline_segments": len(leg.source_segments),
            }
        )
    by_trip_stops: dict[int, list[dict]] = {pk: [] for pk in ids}
    for stop in stops:
        by_trip_stops[stop.trip_id].append(
            {
                "id": stop.pk,
                "kind": stop.kind,
                "name": stop.place.name,
                "arrive_utc": stop.arrive_utc,
                "depart_utc": stop.depart_utc,
                "tz": stop.tz,
                "leg_id": stop.leg_id,
            }
        )
    out = []
    for t in trips:
        det = detections.get(t.pk)
        k = position.get(t.pk)
        out.append(
            {
                "id": t.pk,
                "title": t.title,
                "status": t.status,
                "source": t.source,
                "start_date": t.start_date,
                "end_date": t.end_date,
                "date_precision": t.date_precision,
                "created_at": t.created_at,
                "needs_review": t.needs_review,
                "detection": {
                    "kind": det.kind,
                    "start_utc": det.time_range.lower,
                    "end_utc": det.time_range.upper,
                    "evidence": det.evidence,
                }
                if det is not None
                else None,
                "legs": by_trip_legs[t.pk],
                "stops": by_trip_stops[t.pk],
                "previous_id": neighbours[k - 1] if k is not None and k > 0 else None,
                "next_id": neighbours[k + 1] if k is not None and k + 1 < len(neighbours) else None,
                "suggested_for": [
                    {
                        "id": h.pk,
                        "title": h.title,
                        "start_date": h.start_date,
                        "end_date": h.end_date,
                    }
                    for pk in ((det.evidence or {}).get("suggested_for", []) if det else [])
                    if (h := hosts.get(int(pk))) is not None
                ],
            }
        )
    return out


@router.get("/review/candidates", response=list[CandidateOut], operation_id="listCandidates")
def list_candidates(request, params: Query[CandidateListParams]):
    """The caller's trip candidates of every kind, oldest first, with legs, stops, evidence and
    their neighbours in the queue."""
    _require_reviewer(request)
    trips = Trip.objects.filter(owner_id=request.user.pk, status=Trip.Status.CANDIDATE)
    if params.source:
        trips = trips.filter(source__in=params.source)
    return rows(list(trips.order_by("start_date", "pk")[: params.limit]), request.user.pk)


@router.post(
    "/review/candidates/{trip_id}/confirm",
    response=CandidateOut,
    operation_id="confirmCandidate",
)
def confirm_candidate(request, trip_id: int):
    """Confirm and lock: from now on no import or detection run changes it (a changed source
    only flags it); the owner still edits it."""
    trip = _candidate(request, trip_id)
    try:
        candidates.confirm(trip)
    except TripError as error:
        _fail(error)
    return rows([trip], request.user.pk)[0]


@router.post(
    "/review/candidates/{trip_id}/reject",
    response={204: None},
    operation_id="rejectCandidate",
)
def reject_candidate(request, trip_id: int):
    """Delete the candidate; the same guess (its fingerprint) is never proposed again. The
    history it came from stays."""
    trip = _candidate(request, trip_id)
    try:
        candidates.reject(request.user, trip)
    except TripError as error:
        _fail(error)
    return Status(204, None)


@router.post(
    "/review/candidates/{trip_id}/split",
    response=list[CandidateOut],
    operation_id="splitCandidate",
)
def split_candidate(request, trip_id: int, payload: ReviewSplitIn):
    """Split after a leg: the later legs (and the stops only they use) become a new
    candidate."""
    trip = _candidate(request, trip_id)
    from travel.flights import grouping

    title = payload.title.strip() or f"{trip.title} (2)"[:200]
    try:
        first, second = candidates.split(request.user, trip, payload.after_leg_id, title=title)
        if trip.source == Trip.Source.FLIGHT_IMPORT:
            grouping.refresh_fingerprint(request.user.pk, first)
            grouping.refresh_fingerprint(request.user.pk, second)
    except TripError as error:
        _fail(error)
    return rows([first, second], request.user.pk)


@router.post(
    "/review/candidates/{trip_id}/attach",
    response=AttachOut,
    operation_id="attachCandidate",
)
def attach_candidate(request, trip_id: int, payload: AttachIn):
    """Add the candidate's legs and stops to a confirmed trip it was suggested for (it overlaps
    that trip, which has no timed legs there): the trip keeps everything it had; the candidate
    is deleted and not proposed again."""
    trip = _candidate(request, trip_id)
    target = Trip.objects.filter(pk=payload.trip_id).first()
    if (
        target is None
        or not policy.can_edit_trip_core(request.user, target)
        or not policy.can_edit_stops(request.user, target)
    ):
        raise HttpError(404, "trip not found")
    legs = Leg.objects.filter(trip=trip).count()
    stops = Stop.objects.filter(trip=trip).count()
    try:
        candidates.attach(request.user, trip, target)
    except TripError as error:
        _fail(error)
    return {"trip_id": target.pk, "legs_added": legs, "stops_added": stops}


@router.post("/review/merge", response=CandidateOut, operation_id="mergeCandidates")
def merge_candidates(request, payload: MergeIn):
    """Merge two of the caller's candidates (the queue offers a candidate's neighbour) into
    the earlier one."""
    a, b = payload.ids
    if a == b:
        raise HttpError(422, "two different candidates are needed")
    first, second = _candidate(request, a), _candidate(request, b)
    try:
        merged = candidates.merge(request.user, first, second)
    except TripError as error:
        _fail(error)
    return rows([merged], request.user.pk)[0]


@router.post("/review/detect", response={202: QueuedOut}, operation_id="detectTrips")
def detect_trips(request):
    """Queue trip detection over all the caller's history (it also runs nightly, after
    imports and after home-period changes)."""
    if not policy.can_detect_trips(request.user):
        raise HttpError(403, "your role has no raw history")
    from travel.history.tasks import queue_trip_detection

    queue_trip_detection(request.user.pk)
    return Status(202, {"queued": True})


# --- Detection settings (trip-detection.md §11's table; D-250) ---------------------------------


class DetectionSettingsValues(Schema):
    home_radius_m: float
    day_trip_min_km: float
    day_trip_min_hours: float
    night_start: str = Field(description="HH:MM local, before night_end (no crossing midnight)")
    night_end: str
    stay_radius_m: float
    stay_min_minutes: float
    min_mode_minutes: float


class SettingBounds(Schema):
    min: float
    max: float


class DetectionSettingsOut(Schema):
    values: DetectionSettingsValues = Field(description="what detection uses now")
    defaults: DetectionSettingsValues
    bounds: dict[str, SettingBounds] = Field(description="accepted range of each number")
    customized: bool = Field(description="the caller saved settings of their own")
    queued: bool = Field(False, description="a detection run was queued with the save")


class DetectionSettingsIn(Schema):
    values: dict = Field(
        description="the settings to save (missing ones take the default); every value is "
        "checked and any error refuses the whole save (422)"
    )
    detect: bool = Field(True, description="queue a detection run over all history after saving")


def _require_detector(request) -> None:
    if not policy.can_detect_trips(request.user):
        raise HttpError(403, "your role has no raw history")


def _settings_out(user, *, queued: bool = False) -> dict:
    from travel.accounts.models import UserPreference
    from travel.core.choices import DeviceClass
    from travel.history import trip_detection as detection

    customized = UserPreference.objects.filter(
        user_id=user.pk, key=detection.PREFERENCE_KEY, device_class=DeviceClass.ANY
    ).exists()
    return {
        "values": detection.load_settings(user.pk).as_dict(),
        "defaults": detection.Settings().as_dict(),
        "bounds": {k: {"min": lo, "max": hi} for k, (lo, hi) in detection.BOUNDS.items()},
        "customized": customized,
        "queued": queued,
    }


@router.get("/review/settings", response=DetectionSettingsOut, operation_id="getDetectionSettings")
def get_detection_settings(request):
    """The caller's trip detection settings, the defaults and each number's accepted range."""
    _require_detector(request)
    return _settings_out(request.user)


@router.put("/review/settings", response=DetectionSettingsOut, operation_id="setDetectionSettings")
def set_detection_settings(request, payload: DetectionSettingsIn):
    """Save the caller's detection settings (the `trip_detection` preference) and, by default,
    queue detection over all their history: unreviewed candidates are rebuilt under the new
    settings; confirmed, locked and edited trips never change (rule 7)."""
    from travel.accounts.models import UserPreference
    from travel.core.choices import DeviceClass
    from travel.history import trip_detection as detection

    _require_detector(request)
    settings, errors = detection.validate_settings(payload.values)
    if errors:
        raise HttpError(422, "; ".join(f"{k}: {v}" for k, v in sorted(errors.items())))
    UserPreference.objects.update_or_create(
        user=request.user,
        key=detection.PREFERENCE_KEY,
        device_class=DeviceClass.ANY,
        defaults={"value": settings.as_dict()},
    )
    if payload.detect:
        from travel.history.tasks import queue_trip_detection

        queue_trip_detection(request.user.pk)
    return _settings_out(request.user, queued=payload.detect)


def _flag_row(flag: ReviewFlag) -> dict:
    return {
        "id": flag.pk,
        "trip_id": flag.trip_id,
        "trip_title": flag.trip.title,
        "trip_status": flag.trip.status,
        "reason": flag.reason,
        "details": flag.details,
        "created_at": flag.created_at,
        "resolved_at": flag.resolved_at,
    }


@router.get("/review/flags", response=list[FlagOut], operation_id="listReviewFlags")
def list_review_flags(request, include_resolved: bool = False):
    """Review flags on the caller's own trips (a source changed, rule 7), newest first."""
    _require_reviewer(request)
    flags = ReviewFlag.objects.filter(trip__owner_id=request.user.pk).select_related("trip")
    if not include_resolved:
        flags = flags.filter(resolved_at__isnull=True)
    return [_flag_row(f) for f in flags.order_by("-created_at", "-pk")[:MAX_CANDIDATES]]


@router.post("/review/flags/{flag_id}/resolve", response=FlagOut, operation_id="resolveReviewFlag")
def resolve_review_flag(request, flag_id: int):
    """Mark the flag resolved (the trip stays as it is); the trip leaves the review list when
    no open flag is left."""
    flag = ReviewFlag.objects.select_related("trip").filter(pk=flag_id).first()
    if flag is None or not policy.can_resolve_review_flag(request.user, flag.trip):
        raise HttpError(404, "flag not found")
    if flag.resolved_at is None:
        flag.resolved_at = timezone.now()
        flag.resolved_by = request.user
        flag.save(update_fields=["resolved_at", "resolved_by"])
        if not ReviewFlag.objects.filter(trip=flag.trip, resolved_at__isnull=True).exists():
            Trip.objects.filter(pk=flag.trip_id).update(needs_review=False)
    return _flag_row(flag)


# --- Applying a trip sheet's version (item 43g, trip-sheet.md §28.14, D-280) ------------------


class SheetFlagReviewOut(Schema):
    flag_id: int
    trip_id: int
    trip_title: str
    state: str = Field(
        description="current (can be applied), newer_sheet (a later import replaced it: see "
        "newer_flag_id), resolved, or gone (the sheet no longer stands for this trip)"
    )
    message: str
    newer_flag_id: int | None
    tab: str = Field(description="the spreadsheet tab")
    original_name: str | None = Field(description="the uploaded file's name")
    imported_at: dt.datetime | None
    trip_updated_at: dt.datetime = Field(description="send back as `seen` when applying")
    trip_changed: bool = Field(description="the trip was saved again after the flag was raised")
    diff: SheetDiffOut | None = Field(
        description="the sheet against the trip as it is now (null unless current); rows "
        "carry sheet_key, kept rows stop_id / leg_id"
    )
    leg_needs: dict[str, list[str]] = Field(
        description="leg sheet key -> new stops (sheet keys) it starts or ends at: apply them too"
    )
    unknown_people: list[str] = Field(
        description="names no person matches: applying them needs create_people"
    )


class SheetApplyIn(Schema):
    seen: dt.datetime | None = Field(description="trip_updated_at from the review")
    trip_fields: list[str] = Field([], description="trip fields to take from the sheet")
    people: list[str] = Field([], description="people to add to the trip, by name")
    tags: list[str] = Field([], description="tags to add, by name")
    stops: list[str] = Field([], description="added or changed stops to apply, by sheet_key")
    legs: list[str] = Field([], description="added or changed legs to apply, by sheet_key")
    remove_stops: list[int] = Field(
        [], description="stops the sheet no longer has to delete (ids of the kept rows)"
    )
    remove_legs: list[int] = Field([], description="core legs the sheet no longer has to delete")
    create_people: bool = Field(False, description="create the unknown people picked (Q-20)")


class SheetApplyOut(Schema):
    flag: FlagOut
    applied: dict = Field(description="what was applied, as sent")
    declined: dict = Field(description="what the sheet offered and was kept as in the app")
    resolved_flag_ids: list[int] = Field(description="this flag and older ones it replaced")


class SheetApplyConflictOut(Schema):
    detail: str
    state: str | None = Field(
        None, description="409: newer_sheet, resolved, gone or trip_changed (look again)"
    )
    newer_flag_id: int | None = None
    stops: list[str] = Field([], description="422: new stops the picked legs need")
    unknown: dict | None = Field(None, description="422: picks the current diff doesn't offer")


@router.get(
    "/review/flags/{flag_id}/sheet",
    response=SheetFlagReviewOut,
    operation_id="getSheetFlagReview",
)
def get_sheet_flag_review(request, flag_id: int):
    """A trip-sheet flag's sheet against the trip as it is now (recomputed on every look), and
    whether it can still be applied. Only the trip's owner, whose sheet it is (else 404)."""
    _require_reviewer(request)
    try:
        flag = sheet_apply.sheet_flag(request.user, flag_id)
        rev = sheet_apply.review(request.user, flag)
    except sheet_apply.ApplyError as error:
        raise HttpError(error.status, error.message) from None
    record = rev.record
    batch = record.import_batch if record is not None else None
    raw = getattr(batch, "raw_file", None) if batch is not None else None
    return {
        "flag_id": flag.pk,
        "trip_id": rev.trip.pk,
        "trip_title": rev.trip.title,
        "state": rev.state,
        "message": rev.message,
        "newer_flag_id": rev.newer_flag_id,
        "tab": record.tab_name if record else "",
        "original_name": raw.original_name if raw is not None else None,
        "imported_at": record.committed_at if record else None,
        "trip_updated_at": rev.trip.updated_at,
        "trip_changed": rev.trip_changed,
        "diff": rev.diff or None,
        "leg_needs": rev.leg_needs,
        "unknown_people": rev.unknown_people,
    }


@router.post(
    "/review/flags/{flag_id}/apply-sheet",
    response={200: SheetApplyOut, 409: SheetApplyConflictOut, 422: SheetApplyConflictOut},
    operation_id="applySheetVersion",
)
def apply_sheet_version(request, flag_id: int, payload: SheetApplyIn):
    """Apply the picked part of a flagged trip's sheet (nothing picked = keep the app's
    version) through the importer's own path: rows not picked stay, rows the sheet no longer
    has are deleted only when listed in remove_stops / remove_legs, saved routes are never
    recomputed. The flag (and older sheet flags it replaces) resolves, the sheet's link moves to
    this version and the audit log records the choice. 409 when the flag can't be applied any
    more or the trip changed since `seen`: look again."""
    _require_reviewer(request)
    choice = Selection(
        trip_fields=set(payload.trip_fields),
        people=set(payload.people),
        tags=set(payload.tags),
        stops=set(payload.stops),
        legs=set(payload.legs),
        remove_stops=set(payload.remove_stops),
        remove_legs=set(payload.remove_legs),
    )
    try:
        flag = sheet_apply.sheet_flag(request.user, flag_id)
        done = sheet_apply.apply(
            request.user, flag, choice, seen=payload.seen, create_people=payload.create_people
        )
    except sheet_apply.ApplyError as error:
        if error.status in (409, 422):
            return Status(error.status, {"detail": error.message, **error.details})
        raise HttpError(error.status, error.message) from None
    done.flag.trip = done.trip
    return {
        "flag": _flag_row(done.flag),
        "applied": done.applied,
        "declined": done.declined,
        "resolved_flag_ids": done.resolved_flag_ids,
    }
