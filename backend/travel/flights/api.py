"""Imported flights and the reference-data attribution list (PLAN.md §12, §17).

Flight records are their owner's raw history: row-level security returns only the caller's
rows (the queries never filter by owner for permission purposes)."""

import datetime as dt

from django.db.models import Case, IntegerField, Q, Value, When
from ninja import Field, Query, Router, Schema, Status
from ninja.errors import HttpError

from travel.core import policy
from travel.geo.models import Airport, DatasetVersion
from travel.trips import candidates
from travel.trips.models import Leg, Trip
from travel.trips.services import TripError

from . import grouping
from .models import FlightLink, FlightRecord

router = Router(tags=["flights"])


class IssueOut(Schema):
    field: str
    reason: str
    detail: str = ""


class FlightRecordOut(Schema):
    id: int
    import_batch_id: int | None
    row_number: int
    status: str
    problems: list[IssueOut]
    warnings: list[IssueOut]
    trip_key: str
    date: dt.date | None
    date_precision: str
    dep_time: dt.time | None
    arr_time: dt.time | None
    arr_date: dt.date | None
    from_code: str
    to_code: str
    origin_airport_id: int | None
    destination_airport_id: int | None
    origin_iata: str | None
    destination_iata: str | None
    airline_text: str
    airline_id: int | None
    airline_name: str | None
    flight_number: str
    aircraft_text: str
    aircraft_type_id: int | None
    registration: str
    seat: str
    cabin_class: str
    seat_type: str
    purpose: str
    notes: str
    participants: list[str]

    @staticmethod
    def resolve_origin_iata(obj: FlightRecord) -> str | None:
        return (
            (obj.origin_airport.iata_code or obj.origin_airport.ident)
            if obj.origin_airport
            else None
        )

    @staticmethod
    def resolve_destination_iata(obj: FlightRecord) -> str | None:
        airport = obj.destination_airport
        return (airport.iata_code or airport.ident) if airport else None

    @staticmethod
    def resolve_airline_name(obj: FlightRecord) -> str | None:
        return obj.airline.name if obj.airline else None


class DatasetOut(Schema):
    name: str
    title: str
    version: str
    source_date: dt.date | None
    source_url: str
    homepage_url: str
    license: str
    license_url: str
    attribution: str
    row_count: int
    loaded_at: dt.datetime


@router.get("/flights/records", response=list[FlightRecordOut], operation_id="listFlightRecords")
def list_flight_records(
    request, status: FlightRecord.Status | None = None, import_batch: int | None = None
):
    if not policy.can_access_raw_history(request.user, request.user.pk):
        raise HttpError(403, "not allowed")
    records = FlightRecord.objects.select_related(
        "origin_airport", "destination_airport", "airline"
    )
    if status:
        records = records.filter(status=status)
    if import_batch is not None:
        records = records.filter(import_batch_id=import_batch)
    return records[:5000]


@router.get("/reference/datasets", response=list[DatasetOut], operation_id="listDatasets")
def list_datasets(request):
    """Loaded reference datasets with their licenses: the attribution page."""
    if not policy.is_family(request.user):
        raise HttpError(403, "not allowed")
    return DatasetVersion.objects.order_by("name")


class AirportOut(Schema):
    id: int
    iata_code: str
    icao_code: str
    ident: str
    name: str
    municipality: str
    iso_country: str
    type: str
    lon: float
    lat: float


class AirportSearchIn(Schema):
    q: str = Field(min_length=2, max_length=64, description="code, name or city")
    limit: int = Field(20, ge=1, le=50)


@router.get("/reference/airports", response=list[AirportOut], operation_id="searchAirports")
def search_airports(request, params: Query[AirportSearchIn]):
    """Airports by code (IATA, ICAO, ident: exact) or name/city (contains), for flight legs and
    stops. Exact code matches first, then airports with scheduled service, then by name."""
    if not policy.is_family(request.user):
        raise HttpError(403, "not allowed")
    term = params.q.strip()
    code = term.upper()
    exact = Q(iata_code=code) | Q(icao_code=code) | Q(ident=code)
    rows = (
        Airport.objects.filter(exact | Q(name__icontains=term) | Q(municipality__icontains=term))
        .exclude(type="closed", iata_code="")
        .annotate(
            exact_rank=Case(
                When(exact, then=Value(0)), default=Value(1), output_field=IntegerField()
            )
        )
        .order_by("exact_rank", "-scheduled_service", "name")[: params.limit]
    )
    return [
        {
            **{
                f: getattr(a, f)
                for f in (
                    "id",
                    "iata_code",
                    "icao_code",
                    "ident",
                    "name",
                    "municipality",
                    "iso_country",
                    "type",
                )
            },
            "lon": a.point.x,
            "lat": a.point.y,
        }
        for a in rows
    ]


# --- Grouping into trips and the candidate review (milestone 3.3, D-123) ----------------------


class FlightOverviewOut(Schema):
    records: int
    unmatched: int = Field(description="records whose codes didn't resolve (fix and re-import)")
    pending: int = Field(description="resolved records not yet grouped (run the grouping)")
    linked: int = Field(description="records standing for a leg")
    dismissed: int = Field(description="records whose leg was deleted or candidate rejected")
    candidates: int = Field(description="trip candidates waiting for review")


class GroupResultOut(Schema):
    matched: int = Field(description="records linked to a flight leg that already existed")
    legs_created: int
    trips_created: int = Field(description="confirmed trips made from a shared trip_key")
    candidates_created: int
    added_to_trips: int = Field(description="trip_key groups added to an existing trip")
    skipped_rejected: int
    arcs_added: int = Field(description="older flight legs of the caller's that got their arc")
    segments_linked: int = Field(description="Timeline FLYING segments linked to flight legs")


class CandidateLegOut(Schema):
    id: int
    sequence: int
    record_id: int | None
    start_utc: dt.datetime | None
    start_tz: str
    time_precision: str
    origin_iata: str | None
    destination_iata: str | None
    airline_name: str | None
    flight_number: str
    distance_m: float | None
    routed: bool
    timeline_segments: int = Field(description="Timeline FLYING segments linked to this leg")


class FlightCandidateOut(Schema):
    id: int
    title: str
    status: str
    start_date: dt.date
    end_date: dt.date
    date_precision: str
    created_at: dt.datetime
    legs: list[CandidateLegOut]


class SplitIn(Schema):
    after_leg_id: int = Field(description="the last leg that stays; later legs form a new trip")


def _code(airport) -> str | None:
    return (airport.iata_code or airport.ident) if airport else None


def _candidate_rows(trips: list[Trip]) -> list[dict]:
    legs = list(
        Leg.objects.filter(trip_id__in=[t.pk for t in trips])
        .select_related("origin_airport", "destination_airport", "airline")
        .order_by("trip_id", "sequence", "pk")
    )
    records = dict(
        FlightLink.objects.filter(leg_id__in=[g.pk for g in legs]).values_list(
            "leg_id", "record_id"
        )
    )
    by_trip: dict[int, list[dict]] = {t.pk: [] for t in trips}
    for leg in legs:
        by_trip[leg.trip_id].append(
            {
                "id": leg.pk,
                "sequence": leg.sequence,
                "record_id": records.get(leg.pk),
                "start_utc": leg.start_utc,
                "start_tz": leg.start_tz,
                "time_precision": leg.time_precision,
                "origin_iata": _code(leg.origin_airport),
                "destination_iata": _code(leg.destination_airport),
                "airline_name": leg.airline.name if leg.airline else None,
                "flight_number": leg.flight_number,
                "distance_m": leg.distance_m,
                "routed": leg.current_route_id is not None,
                "timeline_segments": len(leg.source_segments),
            }
        )
    return [
        {
            **{
                f: getattr(t, f)
                for f in (
                    "id",
                    "title",
                    "status",
                    "start_date",
                    "end_date",
                    "date_precision",
                    "created_at",
                )
            },
            "legs": by_trip[t.pk],
        }
        for t in trips
    ]


def _candidate(request, trip_id: int) -> Trip:
    """A candidate the caller may review, or 404 (RLS hides others' private candidates; the
    policy agrees for any other trip)."""
    trip = Trip.objects.select_related("purpose").filter(pk=trip_id).first()
    if trip is None or not policy.can_review_candidate(request.user, trip):
        raise HttpError(404, "candidate not found")
    return trip


def _fail(error: TripError):
    raise HttpError(error.status, error.message)


@router.get("/flights/overview", response=FlightOverviewOut, operation_id="getFlightOverview")
def flight_overview(request):
    """Counts for the flights page: the caller's own records and candidates."""
    if not policy.can_access_raw_history(request.user, request.user.pk):
        raise HttpError(403, "not allowed")
    records = FlightRecord.objects.filter(owner_id=request.user.pk)
    return {
        "records": records.count(),
        "unmatched": records.filter(status=FlightRecord.Status.UNMATCHED).count(),
        "pending": records.filter(status=FlightRecord.Status.RESOLVED, link__isnull=True).count(),
        "linked": records.filter(link__leg__isnull=False).count(),
        "dismissed": records.filter(link__isnull=False, link__leg__isnull=True).count(),
        "candidates": Trip.objects.filter(
            owner_id=request.user.pk,
            status=Trip.Status.CANDIDATE,
            source=Trip.Source.FLIGHT_IMPORT,
        ).count(),
    }


@router.post("/flights/group", response=GroupResultOut, operation_id="groupFlights")
def group_flights(request):
    """Group the caller's resolved flight records that aren't linked yet (an import does this
    by itself): match existing flight legs, make trips from shared trip keys and candidates
    from the rest, then link Timeline FLYING segments to flight legs."""
    if not policy.can_group_flights(request.user):
        raise HttpError(403, "not allowed")
    try:
        return grouping.group_flights(request.user)
    except TripError as error:
        _fail(error)


@router.get(
    "/flights/candidates", response=list[FlightCandidateOut], operation_id="listFlightCandidates"
)
def list_flight_candidates(request):
    """The caller's trip candidates made from flights, oldest first, with their legs."""
    if not policy.can_group_flights(request.user):
        raise HttpError(403, "not allowed")
    trips = list(
        Trip.objects.filter(
            owner_id=request.user.pk,
            status=Trip.Status.CANDIDATE,
            source=Trip.Source.FLIGHT_IMPORT,
        ).order_by("start_date", "pk")[:500]
    )
    return _candidate_rows(trips)


@router.post(
    "/flights/candidates/{trip_id}/confirm",
    response=FlightCandidateOut,
    operation_id="confirmFlightCandidate",
)
def confirm_flight_candidate(request, trip_id: int):
    trip = _candidate(request, trip_id)
    try:
        candidates.confirm(trip)
    except TripError as error:
        _fail(error)
    return _candidate_rows([trip])[0]


@router.post(
    "/flights/candidates/{trip_id}/split",
    response=list[FlightCandidateOut],
    operation_id="splitFlightCandidate",
)
def split_flight_candidate(request, trip_id: int, payload: SplitIn):
    """Split after a leg: the later legs become a new candidate."""
    trip = _candidate(request, trip_id)

    def move_links(moved: dict[int, int]) -> None:
        for old, new in moved.items():
            FlightLink.objects.filter(owner_id=request.user.pk, leg_id=old).update(leg_id=new)

    later = list(
        FlightRecord.objects.filter(
            link__leg__trip=trip, link__leg__sequence__gt=_sequence(trip, payload.after_leg_id)
        ).select_related("origin_airport", "destination_airport")
    )
    try:
        first, second = candidates.split(
            request.user,
            trip,
            payload.after_leg_id,
            title=grouping.title_for(later) if later else f"{trip.title} (split)"[:200],
            move_refs=move_links,
        )
        grouping.refresh_fingerprint(request.user.pk, first)
        grouping.refresh_fingerprint(request.user.pk, second)
    except TripError as error:
        _fail(error)
    return _candidate_rows([first, second])


def _sequence(trip: Trip, leg_id: int) -> int:
    leg = Leg.objects.filter(trip=trip, pk=leg_id).first()
    if leg is None:
        raise HttpError(422, "unknown leg")
    return leg.sequence


@router.post(
    "/flights/candidates/{trip_id}/reject",
    response={204: None},
    operation_id="rejectFlightCandidate",
)
def reject_flight_candidate(request, trip_id: int):
    """Delete the candidate. Its flight records stay (raw history) but aren't grouped again."""
    trip = _candidate(request, trip_id)
    try:
        candidates.reject(request.user, trip)
    except TripError as error:
        _fail(error)
    return Status(204, None)
