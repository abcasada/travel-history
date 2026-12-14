"""Upload and import endpoints (PLAN.md §17). The same API serves the browser (session + CSRF)
and the Android companion (bearer token).

The upload endpoints and `GET /imports/{id}` also take the companion's upload token when it was
given the `imports` scope at pairing (item 44c, D-430; docs/companion-upload.md): Timeline and
GPX files only, its own uploads and their batches only. Every other endpoint refuses the token.
"""

import datetime as dt
import gzip
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from ninja import Field, Query, Router, Schema, Status
from ninja.errors import HttpError

from travel.core import policy
from travel.core.api_auth import IMPORT_AUTH

from . import coverage, home_api, tiles, trip_comparison, uploads
from .models import CoverageReport, ImportBatch, PointSource, RawFile, UploadSession

router = Router(tags=["imports"])
router.add_router("", home_api.router)


class UploadIn(Schema):
    filename: str
    size: int
    kind: ImportBatch.Kind
    content_type: str = ""


class UploadOut(Schema):
    id: uuid.UUID
    filename: str
    kind: str
    total_size: int
    chunk_size: int
    received_bytes: int
    next_index: int
    status: str
    import_batch_id: int | None


class ImportBatchOut(Schema):
    id: int
    kind: str
    status: str
    original_name: str | None
    size_bytes: int | None
    summary: dict
    error: str
    created_at: dt.datetime
    finished_at: dt.datetime | None

    # The upload token reads no raw file (history 0017): select_related then finds none.
    @staticmethod
    def resolve_original_name(obj: ImportBatch) -> str | None:
        raw = obj.raw_file if obj.raw_file_id else None
        return raw.original_name if raw else None

    @staticmethod
    def resolve_size_bytes(obj: ImportBatch) -> int | None:
        raw = obj.raw_file if obj.raw_file_id else None
        return raw.size_bytes if raw else None


def _token(request):
    return getattr(request, "upload_token", None)


def _session(request, upload_id: uuid.UUID) -> UploadSession:
    sessions = UploadSession.objects.filter(owner=request.user)
    if _token(request) is not None:
        sessions = sessions.filter(upload_token=_token(request))  # its own only (RLS agrees)
    return get_object_or_404(sessions, pk=upload_id)


def _sender_session(request, upload_id: uuid.UUID) -> UploadSession:
    """An upload that only whoever started it sends to and completes: the companion's token its
    own, the browser (or an OIDC bearer) the rest. Row-level security refuses anyone else's
    completion (history 0017); this says so with a 409 first."""
    session = _session(request, upload_id)
    token = _token(request)
    if session.upload_token_id != (token.pk if token is not None else None):
        raise HttpError(409, "this upload is sent by the companion device that started it")
    return session


def _raise(error: uploads.UploadError):
    raise HttpError(error.status, error.message)


@router.post("/uploads", response={201: UploadOut}, operation_id="createUpload", auth=IMPORT_AUTH)
def create_upload(request, payload: UploadIn):
    """Start an import upload. The companion's upload token (scope `imports`) may send only
    `google_timeline` and `gpx` (422 otherwise)."""
    if not policy.can_import_with_token(request.user, _token(request)):
        raise HttpError(403, "your role cannot import data")
    via = (
        RawFile.UploadedVia.COMPANION
        if getattr(request, "via_bearer", False) or _token(request) is not None
        else RawFile.UploadedVia.WEB
    )
    try:
        session = uploads.create_session(
            request.user.pk,
            filename=payload.filename,
            size=payload.size,
            kind=payload.kind,
            content_type=payload.content_type,
            uploaded_via=via,
            upload_token=_token(request),
        )
    except uploads.UploadError as error:
        _raise(error)
    return Status(201, session)


@router.get("/uploads/{upload_id}", response=UploadOut, operation_id="getUpload", auth=IMPORT_AUTH)
def get_upload(request, upload_id: uuid.UUID):
    return _session(request, upload_id)


@router.put(
    "/uploads/{upload_id}/chunks/{index}",
    response=UploadOut,
    operation_id="putChunk",
    auth=IMPORT_AUTH,
)
def put_chunk(request, upload_id: uuid.UUID, index: int):
    """Body: the raw chunk bytes (application/octet-stream); header X-Chunk-SHA256."""
    session = _sender_session(request, upload_id)
    sha256 = request.headers.get("X-Chunk-SHA256", "")
    if len(sha256) != 64:
        raise HttpError(422, "X-Chunk-SHA256 header required")
    try:
        length = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        raise HttpError(411, "Content-Length required") from None
    try:
        return uploads.receive_chunk(session, index, request, length, sha256)
    except uploads.UploadError as error:
        _raise(error)


@router.post(
    "/uploads/{upload_id}/complete",
    response={202: ImportBatchOut},
    operation_id="completeUpload",
    auth=IMPORT_AUTH,
)
def complete_upload(request, upload_id: uuid.UUID):
    try:
        batch = uploads.complete(_sender_session(request, upload_id))
    except uploads.UploadError as error:
        _raise(error)
    return Status(202, batch)


@router.delete(
    "/uploads/{upload_id}", response={204: None}, operation_id="abortUpload", auth=IMPORT_AUTH
)
def abort_upload(request, upload_id: uuid.UUID):
    session = _session(request, upload_id)
    if session.status == UploadSession.Status.OPEN:
        uploads.abort(session)
    return Status(204, None)


@router.get("/imports", response=list[ImportBatchOut], operation_id="listImports")
def list_imports(request):
    return (
        ImportBatch.objects.filter(owner=request.user)
        .select_related("raw_file")
        .order_by("-created_at")[:200]
    )


@router.get(
    "/imports/{batch_id}", response=ImportBatchOut, operation_id="getImport", auth=IMPORT_AUTH
)
def get_import(request, batch_id: int):
    """One import. The companion's upload token reads only the batches its own uploads made,
    without the raw file's name and size (it sent the file itself)."""
    batches = ImportBatch.objects.select_related("raw_file").filter(owner=request.user)
    if _token(request) is not None:
        batches = batches.filter(upload_token=_token(request))
    return get_object_or_404(batches, pk=batch_id)


# --- Raw-history map (milestone 2.3, PLAN.md §14) -------------------------------------------
# Row-level security limits every query below to the caller's own history; the policy check is
# the app-level half of the same rule (never the Admin, never another member).

MVT = "application/vnd.mapbox-vector-tile"
_TILE_DOC = {
    "responses": {
        200: {"description": "Mapbox Vector Tile", "content": {MVT: {}}},
        404: {"description": "Tile outside the supported zoom range or grid"},
        503: {"description": "Tile took too long; narrow the date range or zoom in"},
    }
}


def _require_raw_history(request) -> None:
    if not policy.can_access_raw_history(request.user, request.user.pk):
        raise HttpError(403, "no access to raw history")


class TimeRangeIn(Schema):
    start: dt.datetime | None = Field(None, alias="from", description="inclusive, with offset")
    end: dt.datetime | None = Field(None, alias="to", description="exclusive, with offset")


class PointsTileIn(TimeRangeIn):
    source: str | None = Field(None, description="comma-separated point sources")


class CoverageIn(Schema):
    first: dt.date = Field(alias="from")
    last: dt.date = Field(alias="to")
    tz: str = Field("UTC", description="IANA zone that defines the local days")


def _range(params: TimeRangeIn) -> tuple[dt.datetime | None, dt.datetime | None]:
    start, end = params.start, params.end
    for value in (start, end):
        if value is not None and value.tzinfo is None:
            raise HttpError(422, "'from' and 'to' need a UTC offset")
    if start is not None and end is not None and end <= start:
        raise HttpError(422, "'to' must be after 'from'")
    return start, end


def _sources(source: str | None) -> list[str] | None:
    if not source:
        return None
    picked = [s for s in source.split(",") if s]
    if not set(picked) <= set(PointSource.values):
        raise HttpError(422, "unknown point source")
    return picked


def _tile_response(request, make) -> HttpResponse:
    try:
        tile = make()
    except tiles.TileError as error:
        raise HttpError(404, str(error)) from None
    except tiles.TileTimeout:
        response = HttpResponse("tile took too long", status=503, content_type="text/plain")
        response["Retry-After"] = "30"
        return response
    data = tile.data
    response = HttpResponse(content_type=MVT)
    if data and "gzip" in request.headers.get("Accept-Encoding", ""):
        data = gzip.compress(data, compresslevel=5)
        response["Content-Encoding"] = "gzip"
    response.content = data
    response["Vary"] = "Accept-Encoding, Cookie"
    # Private history: the browser may reuse it briefly, shared caches never.
    response["Cache-Control"] = "private, max-age=300"
    response["X-Tile-Aggregated"] = "1" if tile.aggregated else "0"
    if tile.truncated:
        response["X-Tile-Truncated"] = "1"
    return response


@router.get(
    "/history/tiles/{z}/{x}/{y}.mvt",
    operation_id="getHistoryPointsTile",
    tags=["history"],
    openapi_extra=_TILE_DOC,
)
def history_points_tile(request, z: int, x: int, y: int, params: Query[PointsTileIn]):
    """The caller's raw location points as a vector tile (layer `points`). Below zoom 14, and in
    dense tiles above it, points are counted into a grid (`n` = points in the cell); otherwise
    each point is a feature with `ts` (epoch seconds) and `src`."""
    _require_raw_history(request)
    start, end = _range(params)
    sources = _sources(params.source)
    return _tile_response(
        request, lambda: tiles.points_tile(z, x, y, start=start, end=end, sources=sources)
    )


@router.get(
    "/history/segments/tiles/{z}/{x}/{y}.mvt",
    operation_id="getHistorySegmentsTile",
    tags=["history"],
    openapi_extra=_TILE_DOC,
)
def history_segments_tile(request, z: int, x: int, y: int, params: Query[TimeRangeIn]):
    """The caller's current Timeline segments as a vector tile (layer `segments`; zoom 5 and
    up): visits as points, activities and paths as lines, with `id`, `kind`, `activity`,
    `semantic`, `t0`/`t1` (epoch seconds). Tiles with too many segments are merged
    (`X-Tile-Aggregated: 1`): geometries snapped to a coarse lattice, identical ones combined
    into one feature with `n` (how many), `kind`, `activity` and the span `t0`/`t1`, no `id`."""
    _require_raw_history(request)
    start, end = _range(params)
    return _tile_response(request, lambda: tiles.segments_tile(z, x, y, start=start, end=end))


class CoverageDayOut(Schema):
    day: dt.date
    points: int
    segments: int


class CoverageOut(Schema):
    first_day: dt.date | None
    last_day: dt.date | None
    days: list[CoverageDayOut]


@router.get(
    "/history/coverage", response=CoverageOut, operation_id="getHistoryCoverage", tags=["history"]
)
def history_coverage(request, params: Query[CoverageIn]):
    """Which local days (in IANA zone `tz`) have points or Timeline segments, for the coverage
    strip; at most 400 days per request. Days without data are omitted."""
    _require_raw_history(request)
    try:
        zone = ZoneInfo(params.tz)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise HttpError(422, "unknown time zone") from None
    try:
        return tiles.coverage(params.first, params.last, zone)
    except ValueError as error:
        raise HttpError(422, str(error)) from None
    except tiles.TileTimeout:
        raise HttpError(503, "coverage took too long; try a shorter range") from None


# --- Daily coverage and the bake-off (work-order item 12, tracking.md §9.3, D-140) ----------
# Own rows only: the policy check here and the row policy on history_coveragereport.

MAX_BAKEOFF_DAYS = 400


class BakeoffIn(Schema):
    first: dt.date = Field(alias="from")
    last: dt.date = Field(alias="to")


class CoverageRowOut(Schema):
    source: str
    points: int
    hours_with_points: int
    hours_covered: int
    empty_count: int
    longest_gap_s: int

    @staticmethod
    def resolve_empty_count(obj) -> int:
        return len(obj.empty_hours)


class BakeoffDayOut(Schema):
    day: dt.date
    tz: str
    tz_source: str
    hours_in_day: int
    sources: list[CoverageRowOut]


class BakeoffSummaryOut(Schema):
    first_tracking_day: dt.date | None
    days_compared: int
    days_tracking_ok: int
    share: float | None
    meets_rule: bool
    required_share: float
    required_days: int
    trip_comparison: str = Field(
        description="whether the trip comparison (GET /history/bakeoff/trips) can say anything: "
        "'available', 'no_tracking' (no self-hosted points in the range) or "
        "'no_home_reference' (no confirmed home to detect trips from)"
    )


class BakeoffOut(Schema):
    days: list[BakeoffDayOut]
    summary: BakeoffSummaryOut
    computed_at: dt.datetime | None


class EmptyHourOut(Schema):
    hour: int = Field(description="hours since the local day's start")
    start: dt.datetime = Field(description="local start of the hour, with offset")


class SourceEmptyHoursOut(Schema):
    source: str
    empty_hours: list[EmptyHourOut]


class BakeoffDayDetailOut(Schema):
    day: dt.date
    tz: str
    day_start: dt.datetime
    hours_in_day: int
    sources: list[SourceEmptyHoursOut]


class RefreshOut(Schema):
    days: int
    rows: int


def _bakeoff_range(first: dt.date, last: dt.date) -> None:
    if last < first:
        raise HttpError(422, "'to' is before 'from'")
    if (last - first).days + 1 > MAX_BAKEOFF_DAYS:
        raise HttpError(422, f"at most {MAX_BAKEOFF_DAYS} days per request")


def _source_order(source: str) -> tuple[int, str]:
    # Groups first (what the bake-off compares), then single sources.
    return (0 if source in coverage.GROUPS else 1, source)


@router.get("/history/bakeoff", response=BakeoffOut, operation_id="getBakeoff", tags=["history"])
def history_bakeoff(request, params: Query[BakeoffIn]):
    """The caller's daily coverage per source for local days [from, to] (at most 400), with the
    bake-off's ≥ 95 %-of-days comparison of self-hosted tracking against Google Timeline.
    Days without data are omitted."""
    _require_raw_history(request)
    _bakeoff_range(params.first, params.last)
    rows = list(
        CoverageReport.objects.filter(
            owner_id=request.user.pk, day__range=(params.first, params.last)
        ).order_by("day")
    )
    days: dict[dt.date, dict] = {}
    for row in rows:
        entry = days.setdefault(
            row.day,
            {
                "day": row.day,
                "tz": row.tz,
                "tz_source": row.tz_source,
                "hours_in_day": row.hours_in_day,
                "sources": [],
            },
        )
        entry["sources"].append(row)
    for entry in days.values():
        entry["sources"].sort(key=lambda r: _source_order(r.source))
    summary = coverage.summarize(rows)
    return {
        "days": list(days.values()),
        "summary": {
            **summary.__dict__,
            "required_share": coverage.BAKEOFF_SHARE,
            "required_days": coverage.BAKEOFF_MIN_DAYS,
            "trip_comparison": _trip_comparison_state(request.user, summary),
        },
        "computed_at": max((r.computed_at for r in rows), default=None),
    }


def _trip_comparison_state(user, summary) -> str:
    """Cheap readiness of the trip comparison for the summary (D-250); the comparison itself
    runs detection twice, so the page fetches it separately."""
    from .models import HomePeriod

    if not summary.days_compared:
        return "no_tracking"
    homes = HomePeriod.objects.filter(
        person_id=user.person_id,
        managed_by_id=user.pk,
        status=HomePeriod.Status.CONFIRMED,
        point__isnull=False,
        kind__in=[HomePeriod.Kind.HOME, HomePeriod.Kind.LONG_STAY],
    )
    if user.person_id is None or not homes.exists():
        return "no_home_reference"
    return "available"


class TripSpanOut(Schema):
    kind: str = Field(description="overnight or day")
    start: dt.datetime = Field(description="local time in start_tz, with offset")
    end: dt.datetime = Field(description="local time in end_tz, with offset")
    start_tz: str
    end_tz: str
    start_known: bool = Field(description="left from home (else after a gap in the data)")
    end_known: bool = Field(description="came back home (else the data stops)")
    nights_away: int
    max_distance_km: float


class TripComparisonRowOut(Schema):
    status: str = Field(
        description="matched, split (both found it, cut differently), only_google, "
        "only_tracking (the other source missed it) or outside (reaches beyond the stretch "
        "both sources cover: not compared)"
    )
    google: list[TripSpanOut]
    tracking: list[TripSpanOut]
    start_delta_s: int | None = Field(description="tracking's start minus Google's, seconds")
    end_delta_s: int | None = Field(description="tracking's end minus Google's, seconds")
    boundary_differs: bool = Field(description="a delta over boundary_minutes")


class TripComparisonOut(Schema):
    status: str = Field(
        description="ok, no_tracking, no_google, no_overlap (the two never ran at the same "
        "time) or no_home_reference"
    )
    shared_from: dt.datetime | None = Field(description="when both sources have data")
    shared_to: dt.datetime | None
    boundary_minutes: int
    rows: list[TripComparisonRowOut]
    matched: int = Field(description="rows both found (matched or split)")
    missed_by_tracking: int
    missed_by_google: int
    boundary_differences: int
    no_trip_missed: bool = Field(description="self-hosted tracking missed no trip Google found")


def _trip_span_out(t: trip_comparison.TripSpan) -> dict:
    return {
        "kind": t.kind,
        "start": t.local(t.start, t.start_tz),
        "end": t.local(t.end, t.end_tz),
        "start_tz": t.start_tz,
        "end_tz": t.end_tz,
        "start_known": t.start_known,
        "end_known": t.end_known,
        "nights_away": t.nights_away,
        "max_distance_km": t.max_distance_km,
    }


@router.get(
    "/history/bakeoff/trips",
    response=TripComparisonOut,
    operation_id="getBakeoffTrips",
    tags=["history"],
)
def history_bakeoff_trips(request, params: Query[BakeoffIn]):
    """The bake-off's trip comparison (tracking.md §9.3): trip detection run on Google's history
    and on self-hosted tracking over the same window, with the trips one found and the other
    missed and boundary differences over 30 minutes, for local days [from, to] (at most 400).
    Read-only: no candidate is written."""
    _require_raw_history(request)
    _bakeoff_range(params.first, params.last)
    result = trip_comparison.compare(
        request.user.pk, request.user.person_id, params.first, params.last
    )
    missed_by_tracking = result.count("only_google")
    return {
        "status": result.status,
        "shared_from": result.shared_from,
        "shared_to": result.shared_to,
        "boundary_minutes": trip_comparison.BOUNDARY_MINUTES,
        "rows": [
            {
                "status": r.status,
                "google": [_trip_span_out(t) for t in r.google],
                "tracking": [_trip_span_out(t) for t in r.tracking],
                "start_delta_s": r.start_delta_s,
                "end_delta_s": r.end_delta_s,
                "boundary_differs": r.status in ("matched", "split") and r.boundary_differs,
            }
            for r in result.rows
        ],
        "matched": result.count("matched", "split"),
        "missed_by_tracking": missed_by_tracking,
        "missed_by_google": result.count("only_tracking"),
        "boundary_differences": result.boundary_differences,
        "no_trip_missed": result.status == "ok" and missed_by_tracking == 0,
    }


@router.get(
    "/history/bakeoff/days/{day}",
    response=BakeoffDayDetailOut,
    operation_id="getBakeoffDay",
    tags=["history"],
)
def history_bakeoff_day(request, day: dt.date):
    """One day's empty hours per source, with each hour's local start time."""
    _require_raw_history(request)
    rows = sorted(
        CoverageReport.objects.filter(owner_id=request.user.pk, day=day),
        key=lambda r: _source_order(r.source),
    )
    if not rows:
        raise HttpError(404, "no coverage for that day")
    zone = ZoneInfo(rows[0].tz)
    start = rows[0].day_start
    return {
        "day": day,
        "tz": rows[0].tz,
        "day_start": start.astimezone(zone),
        "hours_in_day": rows[0].hours_in_day,
        "sources": [
            {
                "source": r.source,
                "empty_hours": [
                    {"hour": h, "start": (start + dt.timedelta(hours=h)).astimezone(zone)}
                    for h in r.empty_hours
                ],
            }
            for r in rows
        ],
    }


@router.post(
    "/history/bakeoff/refresh",
    response=RefreshOut,
    operation_id="refreshBakeoff",
    tags=["history"],
)
def history_bakeoff_refresh(request, payload: BakeoffIn):
    """Recompute the caller's coverage for [from, to] now (after an import, say); at most 400
    days. Idempotent."""
    _require_raw_history(request)
    _bakeoff_range(payload.first, payload.last)
    result = coverage.compute_days(request.user.pk, payload.first, payload.last)
    return {"days": result.days, "rows": result.rows}
