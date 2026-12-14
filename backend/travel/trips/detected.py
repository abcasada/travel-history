"""Writing what trip detection found (trip-detection.md §11.10; work-order item 18, D-200).

`run(owner_id, first, last)` detects trips over the owner's raw history (all of it, or the
affected days and the excursions reaching into them) and reconciles them with the trips that
exist. It runs as the owner, under the `detection` system context: the database refuses any
change it would make to a confirmed, locked or edited trip (trips migration 0010).

Which trips a run may touch:

- **Replaceable**: the owner's unreviewed detected candidates (status `candidate`, source
  `detected`, not locked, never edited in the app). A detection with the same fingerprint
  keeps the candidate (same id); when what it was built from changed (`content_hash`) its stops
  and detection-made legs are rebuilt in place. A replaceable candidate in the affected range
  that nothing detected any more is deleted (it was only ever a guess; not rejected, so it may
  come back).
- **Absorbable**: unreviewed flight candidates (source `flight_import`, D-123). Their flight
  legs inside a detected trip's time move into it with their routes and flight links (the
  record's details win over a FLYING segment's), so one trip holds the drive to the airport,
  the flight and the rest. An emptied flight candidate is deleted.
- **Protected**: everything else (confirmed trips, locked ones, candidates the owner edited,
  split or merged). A detection overlapping one by date is dropped (§11 step 8). A protected
  trip that detection made gets a `source_changed` review flag when the raw history inside its
  time range changed (`source_hash`), once per change and never while another source flag is
  open (rule 7); nothing else about it changes.

A detection whose fingerprint the owner rejected is dropped (§11 step 8). Points and segments
are never written here, and nothing is deleted because an import lacks it (rule 6). Saved
routes are never recomputed (rule 5): a candidate's legs carry their own GPS line as version 1
(drive legs wait for item 24's map matching after confirmation, `after_confirm`), and record
legs keep their great-circle versions as they are.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import logging
import zoneinfo
from collections.abc import Sequence
from dataclasses import asdict, dataclass

from django.contrib.gis.geos import LineString, MultiLineString, Point
from django.db import connection
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange
from django.utils import timezone

from travel.core.choices import DatePrecision, TravelMode, Visibility
from travel.core.rls import rls_context
from travel.history import trip_detection as detection
from travel.history.models import DetectionRun

from . import candidates, geocode, services
from .great_circle import ensure_great_circle
from .models import (
    Leg,
    Place,
    RejectedCandidate,
    ReviewFlag,
    Route,
    Stop,
    Trip,
    TripDetection,
    TripParticipant,
)
from .route_versions import _INSERT_SIMPLIFIED, SIMPLIFY_TOLERANCES, _length_m

log = logging.getLogger(__name__)

LOCK = 0x54524950  # first key of the per-owner transaction lock around a detection run
PAD_DAYS = 45  # a range run scans this much history around the affected days (more if needed)
PLACE_REUSE_M = 50.0
FLIGHT_SLACK = dt.timedelta(hours=2)
ENGINE = "history"

# Leg modes that item 24 map-matches once a detected trip is confirmed (routing.md §13.3).
MAP_MATCH_MODES = frozenset({TravelMode.DRIVE, TravelMode.BUS})


@dataclass
class Summary:
    no_history: bool = False
    no_home_reference: bool = False
    excursions: int = 0
    detected: int = 0
    created: int = 0
    rebuilt: int = 0
    unchanged: int = 0
    removed: int = 0
    skipped_rejected: int = 0
    skipped_overlap: int = 0
    suggested: int = 0
    places_removed: int = 0
    flagged: int = 0
    flight_legs_absorbed: int = 0
    flight_candidates_removed: int = 0
    flights_matched: int = 0
    flight_records_released: int = 0


def is_replaceable(trip: Trip) -> bool:
    return (
        trip.status == Trip.Status.CANDIDATE
        and trip.source == Trip.Source.DETECTED
        and not trip.locked
        and trip.edited_in_app_at is None
    )


def is_absorbable(trip: Trip) -> bool:
    return (
        trip.status == Trip.Status.CANDIDATE
        and trip.source == Trip.Source.FLIGHT_IMPORT
        and not trip.locked
        and trip.edited_in_app_at is None
    )


def replaceable_trips(owner_id: int):
    return Trip.objects.filter(
        owner_id=owner_id,
        status=Trip.Status.CANDIDATE,
        source=Trip.Source.DETECTED,
        locked=False,
        edited_in_app_at__isnull=True,
    )


def _day_start(day: dt.date) -> float:
    return dt.datetime.combine(day, dt.time(), tzinfo=dt.UTC).timestamp()


def _range(lo: float, hi: float) -> DateTimeTZRange:
    return DateTimeTZRange(detection.instant(lo), detection.instant(hi), "[]")


def source_hash(owner_id: int, lo: dt.datetime, hi: dt.datetime) -> str:
    """The raw history inside [lo, hi]: how many points and the newest point id (points are
    append-only, so any addition changes them), and the ids of the current segments (a new
    version has a new id)."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT (SELECT count(*) || ':' || coalesce(max(id), 0) FROM history_locationpoint
                     WHERE owner_id = %(o)s AND ts >= %(lo)s AND ts <= %(hi)s),
                   (SELECT coalesce(string_agg(id::text, ',' ORDER BY id), '')
                      FROM history_timelinesegment
                     WHERE owner_id = %(o)s AND is_current AND kind IN ('visit', 'activity')
                       AND start_utc <= %(hi)s AND end_utc >= %(lo)s)
            """,
            {"o": owner_id, "lo": lo, "hi": hi},
        )
        points, segments = cursor.fetchone()
    return hashlib.sha256(f"{points}|{segments}".encode()).hexdigest()


def after_confirm(trip: Trip) -> None:
    """Called when the owner confirms a candidate (`candidates.confirm`): queue map matching
    (item 24, D-270) for the trip's `MAP_MATCH_MODES` legs whose current route is still the GPS
    line detection made (`Route.Kind.GPS`); each match becomes a new frozen `map_matched`
    version (rule 5). Runs in the confirming request, as the owner, outside the `detection`
    context; the matching itself runs in the worker."""
    from .map_matching import queue_after_confirm

    queue_after_confirm(trip)


# --- The run -----------------------------------------------------------------------------------


def run(owner_id: int, first: dt.date | None = None, last: dt.date | None = None) -> dict:
    """Detect the owner's trips over all their history, or over the days `first`..`last` (and
    the excursions reaching into them), and update their candidates. The job body
    `trip_detection` and the task after imports and home-period changes. Runs as the owner
    (inside their RLS context, which this nests). Idempotent."""
    from travel.accounts.models import User

    with rls_context(owner_id, ctx="detection"):
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [LOCK, owner_id])
        user = User.objects.get(pk=owner_id)
        settings = detection.load_settings(owner_id)
        record = DetectionRun.objects.create(
            owner_id=owner_id,
            params={
                "kind": "trips",
                "algorithm": detection.ALGORITHM,
                "settings": settings.as_dict(),
                "range": [d.isoformat() if d else None for d in (first, last)],
            },
        )
        writer = Writer(user, record, settings)
        writer.detect(first, last)
        released = writer.released
        summary = writer.summary
    if released:
        # Flight records whose candidate went away get their own flight candidates again
        # (D-123). Outside the detection context: grouping also links FLYING segments to the
        # legs of confirmed trips, which detection itself may not touch.
        from travel.flights import grouping

        with rls_context(owner_id):
            grouping.group_flights(user)
    with rls_context(owner_id):
        DetectionRun.objects.filter(pk=record.pk).update(
            summary=asdict(summary), finished_at=timezone.now()
        )
    return asdict(summary)


class Writer:
    def __init__(self, user, record: DetectionRun, settings: detection.Settings):
        self.user = user
        self.owner_id = user.pk
        self.record = record
        self.settings = settings
        self.summary = Summary()
        self.places: dict[object, Place] = {}
        self.titles: dict[tuple[float, float], str] = {}
        self.released = 0

    # Detection ---------------------------------------------------------------------------------

    def detect(self, first: dt.date | None, last: dt.date | None) -> None:
        span = detection.data_span(self.owner_id)
        if span is None:
            self.summary.no_history = True
            return
        zones = detection.Zones()
        homes = detection.load_homes(self.owner_id, self.user.person_id, zones)
        self.summary.no_home_reference = not homes
        full = first is None and last is None
        a = span[0] if first is None else _day_start(first) - 86400
        b = span[1] if last is None else _day_start(last) + 2 * 86400
        replaceable = list(replaceable_trips(self.owner_id).values_list("pk", flat=True))
        for det in TripDetection.objects.filter(
            trip_id__in=replaceable, time_range__overlap=_range(a, b)
        ):
            a = min(a, det.time_range.lower.timestamp())
            b = max(b, det.time_range.upper.timestamp())
        linked = self._linked(set(replaceable))
        pad = PAD_DAYS * 86400.0
        while True:
            window = span if full else (max(span[0], a - pad), min(span[1], b + pad))
            found = detection.detect(
                self.owner_id, homes, self.settings, window, span, linked, zones
            )
            cut = [t for t in found.truncated if t[1] >= a and t[0] <= b]
            if full or not cut or window == span:
                break
            pad *= 4
        self.summary.excursions = found.excursions
        plans = [p for p in found.plans if p.found.end >= a and p.found.start <= b]
        self.summary.detected = len(plans)
        self.reconcile(plans, a, b)
        self.check_sources(a, b)
        self.summary.places_removed = drop_unused_places(self.owner_id)

    def _linked(self, replaceable: set[int]) -> set[int]:
        from travel.flights import dedupe

        return dedupe.linked_segment_ids(self.owner_id, exclude_trip_ids=replaceable)

    # Reconciling -------------------------------------------------------------------------------

    def reconcile(self, plans: list[detection.Plan], a: float, b: float) -> None:
        lo = min([detection.instant(a).date(), *(p.start_date for p in plans)])
        hi = max([detection.instant(b).date(), *(p.end_date for p in plans)])
        lo -= dt.timedelta(days=1)
        hi += dt.timedelta(days=1)
        trips = list(
            Trip.objects.filter(owner_id=self.owner_id, start_date__lte=hi, end_date__gte=lo)
        )
        dets = {
            d.trip_id: d for d in TripDetection.objects.filter(trip_id__in=[t.pk for t in trips])
        }
        replaceable = {t.pk: t for t in trips if is_replaceable(t)}
        absorbable = [t for t in trips if is_absorbable(t)]
        protected = [t for t in trips if t.pk not in replaceable and not is_absorbable(t)]
        by_fp = {dets[pk].fingerprint: t for pk, t in replaceable.items() if pk in dets}
        rejected = set(
            RejectedCandidate.objects.filter(
                owner_id=self.owner_id, fingerprint__in=[p.fingerprint for p in plans]
            ).values_list("fingerprint", flat=True)
        )
        kept: set[int] = set()
        for plan in sorted(plans, key=lambda p: p.found.start):
            if plan.fingerprint in rejected:
                self.summary.skipped_rejected += 1
                continue
            overlapping = [
                t
                for t in protected
                if plan.start_date <= t.end_date and t.start_date <= plan.end_date
            ]
            hosts: list[int] = []
            if overlapping:
                hosts = self._suggestion_hosts(plan, overlapping, dets)
                if not hosts:
                    self.summary.skipped_overlap += 1
                    continue
                self.summary.suggested += 1
            existing = by_fp.get(plan.fingerprint)
            if existing is not None and existing.pk not in kept:
                kept.add(existing.pk)
                det = dets[existing.pk]
                absorbed = self._absorbable_legs(plan, absorbable)
                if det.content_hash == plan.content_hash and not absorbed:
                    self.summary.unchanged += 1
                    self._refresh_source(det)
                    if det.evidence.get("suggested_for", []) != hosts:
                        evidence = {**det.evidence, "suggested_for": hosts}
                        TripDetection.objects.filter(pk=det.pk).update(evidence=evidence)
                    continue
                self.build(plan, existing, det, absorbed, hosts)
                self.summary.rebuilt += 1
                continue
            trip = self.build(plan, None, None, self._absorbable_legs(plan, absorbable), hosts)
            kept.add(trip.pk)
            self.summary.created += 1
        for pk, trip in replaceable.items():
            det = dets.get(pk)
            if pk in kept or det is None:
                continue
            if det.time_range.upper.timestamp() < a or det.time_range.lower.timestamp() > b:
                continue
            self._remove(trip)
        self._tidy_flight_candidates(absorbable)

    def _suggestion_hosts(
        self, plan: detection.Plan, overlapping: list[Trip], dets: dict[int, TripDetection]
    ) -> list[int]:
        """The confirmed trips a detection overlapping them is offered to as a suggestion
        (D-250): only trips the owner made by hand or imported (none of them detected, so the
        detection isn't the trip itself) and with no timed leg in the detection's time (their
        legs are already as good as the history's). Empty: the detection is dropped (§11
        step 8)."""
        if any(t.pk in dets or t.status != Trip.Status.CONFIRMED for t in overlapping):
            return []
        ids = [t.pk for t in overlapping]
        timed = Leg.objects.filter(
            trip_id__in=ids,
            time_precision=DatePrecision.EXACT,
            start_utc__lte=detection.instant(plan.found.end),
            end_utc__gte=detection.instant(plan.found.start),
        ).exists()
        return [] if timed else sorted(ids)

    def _remove(self, trip: Trip) -> None:
        """A replaceable candidate nothing detects any more. Flight records linked to its legs
        are released (their links deleted) so the flight grouping takes them back."""
        from travel.flights.models import FlightLink

        released, _ = FlightLink.objects.filter(owner_id=self.owner_id, leg__trip=trip).delete()
        self.released += released
        self.summary.flight_records_released += released
        Trip.objects.filter(pk=trip.pk).delete()
        self.summary.removed += 1

    def _refresh_source(self, det: TripDetection) -> None:
        new = source_hash(self.owner_id, det.time_range.lower, det.time_range.upper)
        if new != det.source_hash:
            TripDetection.objects.filter(pk=det.pk).update(source_hash=new, run=self.record)

    # Flight candidates' legs -------------------------------------------------------------------

    def _absorbable_legs(self, plan: detection.Plan, absorbable: list[Trip]) -> list[Leg]:
        if not absorbable:
            return []
        ids = [
            t.pk
            for t in absorbable
            if t.start_date <= plan.end_date and plan.start_date <= t.end_date
        ]
        if not ids:
            return []
        legs = Leg.objects.filter(trip_id__in=ids, mode=TravelMode.FLIGHT).select_related(
            "current_route"
        )
        return [leg for leg in legs if _leg_inside(plan, leg)]

    def _tidy_flight_candidates(self, absorbable: list[Trip]) -> None:
        for trip in absorbable:
            legs = list(Leg.objects.filter(trip=trip))
            if not legs:
                Trip.objects.filter(pk=trip.pk).delete()
                self.summary.flight_candidates_removed += 1
                continue
            span = candidates.leg_dates(legs)
            if span is not None and span != (trip.start_date, trip.end_date):
                Trip.objects.filter(pk=trip.pk).update(start_date=span[0], end_date=span[1])

    # Building a candidate ----------------------------------------------------------------------

    def build(
        self,
        plan: detection.Plan,
        trip: Trip | None,
        det: TripDetection | None,
        absorbed: list[Leg],
        hosts: Sequence[int] = (),
    ) -> Trip:
        from travel.flights.models import FlightLink

        title = self.title(plan)
        if trip is None:
            trip = services.create_trip(
                self.user,
                {
                    "title": title,
                    "start_date": plan.start_date,
                    "end_date": plan.end_date,
                    "date_precision": DatePrecision.DAY,
                    "visibility": Visibility.PRIVATE,
                },
                source=Trip.Source.DETECTED,
                status=Trip.Status.CANDIDATE,
                in_app=False,
            )
            if self.user.person_id is not None:
                # The owner's own history: they were on it (territory stats count participants,
                # D-180).
                TripParticipant.objects.create(
                    trip=trip, person_id=self.user.person_id, added_by=self.user
                )
            record_legs: list[Leg] = []
        else:
            linked = set(FlightLink.objects.filter(leg__trip=trip).values_list("leg_id", flat=True))
            Leg.objects.filter(trip=trip).exclude(pk__in=linked).delete()
            Stop.objects.filter(trip=trip).delete()
            record_legs = list(Leg.objects.filter(trip=trip))
        for leg in absorbed:
            copy = candidates._copy_leg(self.user, leg, trip, 10_000 + leg.pk, why="absorbed")
            FlightLink.objects.filter(owner_id=self.owner_id, leg_id=leg.pk).update(leg_id=copy.pk)
            Leg.objects.filter(pk=leg.pk).delete()
            record_legs.append(copy)
            self.summary.flight_legs_absorbed += 1
        stops = [self.stop(trip, s) for s in plan.stops]
        created: dict[int, tuple[Leg, detection.PlannedLeg]] = {}
        flight_plans = []
        for index, planned in enumerate(plan.legs):
            twin = _record_twin(planned, record_legs)
            if twin is not None:
                # The record's leg stands for this flight; keep the history's segments on it.
                new = sorted({*twin.source_segments, *planned.seg_ids})
                if new != list(twin.source_segments):
                    Leg.objects.filter(pk=twin.pk).update(source_segments=new)
                continue
            if planned.linked:
                continue  # another trip's flight leg stands for it (it overlaps that trip)
            leg = self.leg(trip, planned, stops, 1_000 + index)
            created[index] = (leg, planned)
            if planned.mode == TravelMode.FLIGHT and len(planned.coords) >= 2:
                flight_plans.append((leg, planned))
        matched = self._match_flights(plan, flight_plans)
        for leg, planned in created.values():
            self.route(leg, planned)
        for stop, planned_stop in zip(stops, plan.stops, strict=True):
            if planned_stop.leg is not None and planned_stop.leg in created:
                Stop.objects.filter(pk=stop.pk).update(leg=created[planned_stop.leg][0])
        made = [leg for leg, _ in created.values()]
        everything = sorted(
            [*made, *record_legs],
            key=lambda g: (g.start_utc or detection.instant(plan.found.end), g.pk),
        )
        for sequence, leg in enumerate(everything, start=1):
            if leg.sequence != sequence:
                Leg.objects.filter(pk=leg.pk).update(sequence=sequence)
        start_date, end_date = plan.start_date, plan.end_date
        span = candidates.leg_dates(record_legs)
        if span is not None:
            start_date, end_date = min(start_date, span[0]), max(end_date, span[1])
        Trip.objects.filter(pk=trip.pk).update(
            title=title,
            start_date=start_date,
            end_date=end_date,
            detection_fingerprint=plan.fingerprint,
            updated_at=timezone.now(),
        )
        evidence = self.evidence(plan, len(absorbed), matched)
        if hosts:
            evidence["suggested_for"] = list(hosts)
        values = {
            "owner_id": self.owner_id,
            "kind": plan.found.kind,
            "fingerprint": plan.fingerprint,
            "time_range": _range(plan.found.start, plan.found.end),
            "content_hash": plan.content_hash,
            "source_hash": source_hash(
                self.owner_id,
                detection.instant(plan.found.start),
                detection.instant(plan.found.end),
            ),
            "algorithm": detection.ALGORITHM,
            "evidence": evidence,
            "run": self.record,
        }
        if det is None:
            TripDetection.objects.create(trip=trip, **values)
        else:
            TripDetection.objects.filter(pk=det.pk).update(updated_at=timezone.now(), **values)
        self.summary.flights_matched += matched
        trip.refresh_from_db()
        return trip

    def _match_flights(self, plan: detection.Plan, flight_plans: list) -> int:
        if not flight_plans:
            return 0
        from travel.flights import matching

        records = matching.open_records(self.owner_id, plan.start_date, plan.end_date)
        if not records:
            return 0
        ends = [
            matching.FlightEnds(
                detection.instant(p.start), detection.instant(p.end), p.coords[0], p.coords[-1]
            )
            for _, p in flight_plans
        ]
        found = matching.match(records, ends)
        for k, record in found.items():
            matching.apply(self.owner_id, flight_plans[k][0], record)
        return len(found)

    def stop(self, trip: Trip, planned: detection.PlannedStop) -> Stop:
        return Stop.objects.create(
            trip=trip,
            place=self.place(planned),
            kind=planned.kind,
            arrive_utc=detection.instant(planned.start),
            depart_utc=detection.instant(planned.end),
            tz=planned.tz,
            time_precision=DatePrecision.EXACT,
            author=self.user,
            source_segment_id=planned.seg_id,
        )

    def place(self, planned: detection.PlannedStop) -> Place:
        """The owner's place for a stay: the one with the same Google place id, else one of
        theirs within 50 m, else a new one named offline ("near <town>, …", D-170)."""
        key = planned.place_id or (round(planned.lon, 4), round(planned.lat, 4))
        if key in self.places:
            return self.places[key]
        place = None
        if planned.place_id:
            place = Place.objects.filter(
                owner_id=self.owner_id, google_place_id=planned.place_id[:255]
            ).first()
        if place is None:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id FROM trips_place
                     WHERE owner_id = %s
                       AND ST_DWithin(point::geography,
                                      ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, %s)
                     ORDER BY point <-> ST_SetSRID(ST_MakePoint(%s, %s), 4326)
                     LIMIT 1
                    """,
                    [
                        self.owner_id,
                        planned.lon,
                        planned.lat,
                        PLACE_REUSE_M,
                        planned.lon,
                        planned.lat,
                    ],
                )
                row = cursor.fetchone()
            if row is not None:
                place = Place.objects.get(pk=row[0])
        if place is None:
            place = Place(
                owner_id=self.owner_id,
                point=Point(round(planned.lon, 6), round(planned.lat, 6), srid=4326),
                google_place_id=planned.place_id[:255],
                source=Place.Source.TIMELINE if planned.place_id else Place.Source.GEOCODED,
                made_by_detection=True,
            )
            geocode.apply_reverse(place)
            if planned.place_id:
                place.source = Place.Source.TIMELINE
            place.save()
        self.places[key] = place
        return place

    def leg(self, trip: Trip, planned: detection.PlannedLeg, stops: list[Stop], seq: int) -> Leg:
        def stop_id(index: int | None) -> int | None:
            return stops[index].pk if index is not None else None

        leg = Leg.objects.create(
            trip=trip,
            sequence=seq,
            mode=planned.mode,
            start_utc=detection.instant(planned.start),
            start_tz=planned.start_tz,
            end_utc=detection.instant(planned.end),
            end_tz=planned.end_tz,
            time_precision=DatePrecision.EXACT,
            origin_stop_id=stop_id(planned.origin_stop),
            destination_stop_id=stop_id(planned.destination_stop),
            author=self.user,
            distance_m=planned.distance_m or None,
            origin_airport_id=planned.origin_airport_id,
            destination_airport_id=planned.destination_airport_id,
            source_segments=sorted(set(planned.seg_ids)),
        )
        return leg

    def route(self, leg: Leg, planned: detection.PlannedLeg) -> None:
        """Version 1 of a detected leg's route: a flight's great circle when both airports are
        known, else the history's own line (kind `gps`)."""
        leg.refresh_from_db()
        if leg.mode == TravelMode.FLIGHT and leg.origin_airport_id and leg.destination_airport_id:
            if ensure_great_circle(self.user, leg) is not None:
                return
        if len(planned.coords) < 2:
            return
        geom = MultiLineString(LineString(planned.coords), srid=4326)
        route = Route.objects.create(
            leg=leg,
            version=1,
            geom=geom,
            kind=Route.Kind.GPS,
            engine=ENGINE,
            sources=[
                {
                    "source": "history",
                    "points": len(planned.coords),
                    "segments": len(planned.seg_ids),
                    "verified": True,
                }
            ],
            produced_at=timezone.now(),
            created_by=self.user,
            source_time_range=_range(planned.start, planned.end),
            length_m=_length_m(geom),
            note="from location history (trip detection)",
        )
        zooms = list(SIMPLIFY_TOLERANCES)
        with connection.cursor() as cursor:
            cursor.execute(
                _INSERT_SIMPLIFIED, [zooms, [SIMPLIFY_TOLERANCES[z] for z in zooms], route.pk]
            )
        Leg.objects.filter(pk=leg.pk).update(current_route=route, distance_m=route.length_m)

    # Words -------------------------------------------------------------------------------------

    def title(self, plan: detection.Plan) -> str:
        far = plan.found.far
        where = ""
        if far is not None:
            key = (round(far[0], 2), round(far[1], 2))
            if key not in self.titles:
                from travel.geo.reverse import reverse_geocode

                found = reverse_geocode(*far)
                name = ""
                if found.place is not None:
                    name = found.place.name
                    if found.place.admin1_name and found.place.admin1_name != name:
                        name = f"{name}, {found.place.admin1_name}"
                elif found.region is not None:
                    name = found.region.name
                elif found.country is not None:
                    name = found.country.name
                self.titles[key] = name
            where = self.titles[key]
        lead = "Day trip" if plan.found.kind == "day" else "Trip"
        return (f"{lead} to {where}" if where else f"{lead} away from home")[:200]

    def evidence(self, plan: detection.Plan, absorbed: int, matched: int) -> dict:
        f = plan.found
        nights = {"away": 0, "inferred": 0, "unknown": 0}
        for night in f.nights:
            if night.state in nights:
                nights[night.state] += 1
        return {
            "kind": f.kind,
            "nights_away": nights["away"] + nights["inferred"],
            "nights_inferred": nights["inferred"],
            "nights_unknown": nights["unknown"],
            "max_distance_km": round(f.max_dist / 1000, 1),
            "hours": round((f.end - f.start) / 3600, 1),
            "start": f.start_kind,
            "end": f.end_kind,
            "home_changed": bool(
                f.start_home and f.end_home and f.start_home.period_id != f.end_home.period_id
            ),
            "legs_from_timeline": sum("timeline" in leg.sources for leg in plan.legs),
            "legs_from_points": sum(set(leg.sources) == {"points"} for leg in plan.legs),
            "stops": len(plan.stops),
            "segments": len(f.seg_ids),
            "points": sum(1 for s in f.samples if s.seg == 0),
            "flight_legs_absorbed": absorbed,
            "flights_matched": matched,
            "algorithm": detection.ALGORITHM,
        }

    # Source changes (rule 7) -------------------------------------------------------------------

    def check_sources(self, a: float, b: float) -> None:
        for det in TripDetection.objects.filter(
            owner_id=self.owner_id, time_range__overlap=_range(a, b)
        ).select_related("trip"):
            trip = det.trip
            if is_replaceable(trip):
                continue
            new = source_hash(self.owner_id, det.time_range.lower, det.time_range.upper)
            if new in (det.source_hash, det.flagged_source_hash):
                continue
            already = ReviewFlag.objects.filter(
                trip=trip, reason=ReviewFlag.Reason.SOURCE_CHANGED, resolved_at__isnull=True
            ).exists()
            if not already:
                ReviewFlag.objects.create(
                    trip=trip,
                    reason=ReviewFlag.Reason.SOURCE_CHANGED,
                    details={"detection_run": self.record.pk, "history": "changed"},
                )
                Trip.objects.filter(pk=trip.pk).update(needs_review=True)
                self.summary.flagged += 1
            TripDetection.objects.filter(pk=det.pk).update(flagged_source_hash=new)


def drop_unused_places(owner_id: int, ids: list[int] | None = None) -> int:
    """Delete the owner's places that trip detection made and no stop uses any more (a
    rejected, removed or rebuilt candidate's), D-250. Places the user or an import made are
    never touched. A place a stop the caller can't see still uses (row-level security hides
    it from the check) is kept: the foreign key refuses its delete, inside a savepoint."""
    from django.db import IntegrityError, transaction

    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT p.id FROM trips_place p
             WHERE p.owner_id = %s AND p.made_by_detection
               AND (%s::bigint[] IS NULL OR p.id = ANY(%s::bigint[]))
               AND NOT EXISTS (SELECT 1 FROM trips_stop s WHERE s.place_id = p.id)
            """,
            [owner_id, ids, ids],
        )
        unused = [row[0] for row in cursor.fetchall()]
    if not unused:
        return 0
    with connection.cursor() as cursor:
        # Django's foreign keys are checked at commit; checking the stop's now, inside the
        # savepoint, lets one refused delete roll back alone.
        cursor.execute(
            """
            SELECT quote_ident(conname) FROM pg_constraint
             WHERE conrelid = 'trips_stop'::regclass AND confrelid = 'trips_place'::regclass
               AND contype = 'f'
            """
        )
        names = ", ".join(row[0] for row in cursor.fetchall())
    removed = 0
    for pk in unused:
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(f"SET CONSTRAINTS {names} IMMEDIATE")
                removed += Place.objects.filter(
                    pk=pk, owner_id=owner_id, made_by_detection=True
                ).delete()[0]
        except IntegrityError:
            continue
        finally:
            with connection.cursor() as cursor:
                cursor.execute(f"SET CONSTRAINTS {names} DEFERRED")
    return removed


def _leg_inside(plan: detection.Plan, leg: Leg) -> bool:
    """A flight candidate's leg falls within the detected trip: its departure inside the
    trip's time (±2 h); a date-only one, its local date inside the trip's dates."""
    if leg.start_utc is None:
        return False
    if leg.time_precision == DatePrecision.EXACT:
        lo = detection.instant(plan.found.start) - FLIGHT_SLACK
        hi = detection.instant(plan.found.end) + FLIGHT_SLACK
        return lo <= leg.start_utc <= hi
    if leg.time_precision == DatePrecision.DAY:
        try:
            zone = zoneinfo.ZoneInfo(leg.start_tz) if leg.start_tz else dt.UTC
        except zoneinfo.ZoneInfoNotFoundError:
            zone = dt.UTC
        day = leg.start_utc.astimezone(zone).date()
        return plan.start_date <= day <= plan.end_date
    return False


def _record_twin(planned: detection.PlannedLeg, record_legs: list[Leg]) -> Leg | None:
    """The record leg (absorbed or kept) standing for the same flight as a planned flight leg:
    the record's time window (±2 h) overlaps it."""
    if planned.mode != TravelMode.FLIGHT:
        return None
    from travel.flights import dedupe

    start, end = detection.instant(planned.start), detection.instant(planned.end)
    for leg in record_legs:
        span = dedupe.window(leg)
        if span is not None and span[0] <= end and start <= span[1]:
            return leg
    return None
