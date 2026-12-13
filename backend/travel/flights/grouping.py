"""Imported flights into trips and legs (docs/design/flights.md §12.4, milestone 3.3, D-123).

For each resolved flight record of the owner that has no link yet:

1. **Match an existing leg.** A flight leg already on one of the owner's trips (typed in the app
   or imported from a trip spreadsheet) between the same airports on the same local date, with
   the same flight number when both have one, stands for the record: the record is linked to it
   and the leg keeps its own values (rule 7); it only gets its great-circle route if it has no
   route yet.
2. **Group the rest.** Records sharing a `trip_key` form one confirmed trip (or join the trip a
   previous import made for that key, or the trip a spreadsheet key of the same name stands
   for). The others are auto-grouped: connections within 36 h from the previous arrival airport
   form a journey; an outbound journey and a later journey back to its origin within 60 days
   form one trip candidate, with whatever journeys lie between. Candidates are private trips
   with status `candidate` until their owner confirms, splits or rejects them (the flights page
   now, the review queue of item 19 later).

Every record gets a `FlightLink`, so a later run never makes a second leg for it; a link whose
leg was deleted (or whose candidate was rejected) keeps the record out of later runs. Records
are never changed and absence from a re-import deletes nothing (rule 6). A re-imported record
that changed after it was linked flags its trip for review instead of changing the leg (rule 7).
"""

from __future__ import annotations

import calendar
import datetime as dt
import hashlib
import zoneinfo
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from django.db.models import Q

from travel.core.choices import DatePrecision, TravelMode, Visibility
from travel.geo.models import Airport
from travel.trips import services
from travel.trips.great_circle import ensure_great_circle
from travel.trips.models import Leg, Purpose, RejectedCandidate, ReviewFlag, Trip, TripSheetLink
from travel.trips.sheet.resolve import nearest_zone

from . import dedupe
from .models import FlightLink, FlightRecord

CONNECTION = dt.timedelta(hours=36)
# Zones guessed from longitude can be an hour or two off; a little slack keeps a tight
# connection a connection.
CONNECTION_SLACK = dt.timedelta(hours=3)
RETURN_DAYS = 60


# --- The pure part: which flights belong together --------------------------------------------


@dataclass(frozen=True)
class Flight:
    record_id: int
    row_key: str
    trip_key: str
    origin: int | None
    destination: int | None
    date: dt.date  # local departure date (first day of the period when imprecise)
    arr_date: dt.date  # local arrival date
    precise: bool  # a day, not a month or year
    dep: dt.datetime | None = None  # UTC, when the departure time is known
    arr: dt.datetime | None = None  # UTC, when the arrival time is known


@dataclass
class Group:
    kind: str  # "key" (shared trip_key) or "auto" (a candidate)
    flights: list[Flight] = field(default_factory=list)
    trip_key: str = ""


def _order(f: Flight):
    return (f.dep or dt.datetime.combine(f.date, dt.time.min, dt.UTC), f.record_id)


def connects(previous: Flight, following: Flight) -> bool:
    """`following` departs from where `previous` arrived, within 36 h of its arrival."""
    if previous.destination is None or previous.destination != following.origin:
        return False
    if previous.arr is not None and following.dep is not None:
        gap = following.dep - previous.arr
        return -CONNECTION_SLACK <= gap <= CONNECTION
    # Without times only dates are known: the same or the next day.
    return 0 <= (following.date - previous.arr_date).days <= 1


def journeys(flights: list[Flight]) -> list[list[Flight]]:
    out: list[list[Flight]] = []
    for flight in sorted(flights, key=_order):
        if out and connects(out[-1][-1], flight):
            out[-1].append(flight)
        else:
            out.append([flight])
    return out


def trips(parts: list[list[Flight]]) -> list[list[Flight]]:
    """An outbound journey and the first later journey back to its origin within 60 days, with
    the journeys between them, form one trip; a journey with no return is a trip of its own."""
    out: list[list[Flight]] = []
    i = 0
    while i < len(parts):
        outbound = parts[i]
        origin, start = outbound[0].origin, outbound[0].date
        last = i
        if outbound[-1].destination != origin:
            for k in range(i + 1, len(parts)):
                back = parts[k]
                if (back[-1].arr_date - start).days > RETURN_DAYS:
                    break
                if back[-1].destination == origin:
                    last = k
                    break
        out.append([f for part in parts[i : last + 1] for f in part])
        i = last + 1
    return out


def plan(flights: list[Flight]) -> list[Group]:
    """Groups in order: shared trip keys first, then auto-groups by date."""
    keyed: dict[str, list[Flight]] = defaultdict(list)
    loose: list[Flight] = []
    single: list[Flight] = []
    for flight in sorted(flights, key=_order):
        if flight.trip_key:
            keyed[flight.trip_key].append(flight)
        elif flight.precise and flight.origin and flight.destination:
            loose.append(flight)
        else:
            single.append(flight)  # a month or a year: nothing to connect it by
    groups = [Group("key", fs, key) for key, fs in keyed.items()]
    auto = [Group("auto", fs) for fs in trips(journeys(loose))] + [
        Group("auto", [f]) for f in single
    ]
    return groups + sorted(auto, key=lambda g: _order(g.flights[0]))


def fingerprint(owner_id: int, flights: list[Flight]) -> str:
    keys = "|".join(sorted(f.row_key for f in flights))
    return hashlib.sha256(f"flights:{owner_id}:{keys}".encode()).hexdigest()


# --- Times and zones -------------------------------------------------------------------------


def airport_zone(airport: Airport, cache: dict[int, str]) -> str:
    """The zone of the nearest gazetteer place (as the trip sheet does, §28.6), else a fixed
    offset from the longitude (`Etc/GMT-9` is UTC+9): good enough to order and connect flights."""
    if airport.pk not in cache:
        found = nearest_zone(airport.point.y, airport.point.x, airport.iso_country)
        if found:
            cache[airport.pk] = found[0]
        else:
            hours = round(airport.point.x / 15)
            cache[airport.pk] = "Etc/UTC" if hours == 0 else f"Etc/GMT{-hours:+d}"
    return cache[airport.pk]


def _local(date: dt.date, time: dt.time | None, zone: str) -> dt.datetime:
    return dt.datetime.combine(date, time or dt.time.min, zoneinfo.ZoneInfo(zone)).astimezone(
        dt.UTC
    )


def _period_end(record: FlightRecord) -> dt.date:
    date = record.date
    if record.date_precision == FlightRecord.DatePrecision.YEAR:
        return dt.date(date.year, 12, 31)
    if record.date_precision == FlightRecord.DatePrecision.MONTH:
        return dt.date(date.year, date.month, calendar.monthrange(date.year, date.month)[1])
    return record.arr_date or date


@dataclass
class Timed:
    """A record's leg times: UTC instants with their zones and precision."""

    start_utc: dt.datetime | None
    start_tz: str
    end_utc: dt.datetime | None
    end_tz: str
    precision: str
    arr_date: dt.date


def leg_times(record: FlightRecord, zones: dict[int, str]) -> Timed:
    start_tz = airport_zone(record.origin_airport, zones)
    end_tz = airport_zone(record.destination_airport, zones)
    if record.date_precision != FlightRecord.DatePrecision.DAY:
        precision = (
            DatePrecision.MONTH
            if record.date_precision == FlightRecord.DatePrecision.MONTH
            else DatePrecision.YEAR
        )
        return Timed(None, start_tz, None, end_tz, precision, _period_end(record))
    arr_date = record.arr_date or record.date
    if record.dep_time is None:
        # A date-only departure is local midnight with precision `day`, as the trip sheet stores
        # date-only times (§28.6).
        end = _local(record.arr_date, None, end_tz) if record.arr_date else None
        start = _local(record.date, None, start_tz)
        return Timed(
            start, start_tz, end if end and end >= start else None, end_tz, "day", arr_date
        )
    start = _local(record.date, record.dep_time, start_tz)
    end = None
    if record.arr_time is not None:
        if record.arr_date is None and record.arr_time < record.dep_time:
            arr_date = record.date + dt.timedelta(days=1)  # overnight, no arrival date given
        end = _local(arr_date, record.arr_time, end_tz)
        if end < start:
            end = None
    return Timed(start, start_tz, end, end_tz, DatePrecision.EXACT, arr_date)


def to_flight(record: FlightRecord, timed: Timed) -> Flight:
    precise = record.date_precision == FlightRecord.DatePrecision.DAY
    exact = timed.precision == DatePrecision.EXACT
    return Flight(
        record_id=record.pk,
        row_key=record.row_key,
        trip_key=record.trip_key,
        origin=record.origin_airport_id,
        destination=record.destination_airport_id,
        date=record.date,
        arr_date=timed.arr_date,
        precise=precise,
        dep=timed.start_utc if exact else None,
        arr=timed.end_utc if exact else None,
    )


# --- Matching legs that already exist --------------------------------------------------------


def _number(value: str) -> str:
    return "".join(value.split()).upper()


def _leg_date(leg: Leg) -> dt.date | None:
    if leg.start_utc is None:
        return None
    if leg.start_tz:
        try:
            return leg.start_utc.astimezone(zoneinfo.ZoneInfo(leg.start_tz)).date()
        except zoneinfo.ZoneInfoNotFoundError:
            pass
    return leg.start_utc.astimezone(dt.UTC).date()


def leg_matches(leg: Leg, record: FlightRecord) -> bool:
    if (leg.origin_airport_id, leg.destination_airport_id) != (
        record.origin_airport_id,
        record.destination_airport_id,
    ):
        return False
    if leg.flight_number and record.flight_number:
        if _number(leg.flight_number) != _number(record.flight_number):
            return False
    if record.date_precision != FlightRecord.DatePrecision.DAY:
        return False  # a month or a year can't single out one leg
    day = _leg_date(leg)
    if day is not None:
        return day == record.date
    return leg.trip.start_date <= record.date <= leg.trip.end_date


def _detected_guess(trip: Trip) -> bool:
    """An unreviewed candidate trip detection made (it rebuilds those; nobody edited it)."""
    return (
        trip.status == Trip.Status.CANDIDATE
        and trip.source == Trip.Source.DETECTED
        and not trip.locked
        and trip.edited_in_app_at is None
    )


# --- Writing trips and legs ------------------------------------------------------------------


def _airport_code(airport: Airport | None) -> str:
    if airport is None:
        return "?"
    return airport.iata_code or airport.icao_code or airport.ident


def title_for(records: list[FlightRecord]) -> str:
    """`MCI → DEN → HNL`: the first origin and every destination where the route moves on."""
    codes = [_airport_code(records[0].origin_airport)]
    for record in records:
        code = _airport_code(record.destination_airport)
        if code != codes[-1]:
            codes.append(code)
    return " → ".join(codes)[:200]


def _leg_data(record: FlightRecord, timed: Timed) -> dict:
    return {
        "mode": TravelMode.FLIGHT,
        "start_utc": timed.start_utc,
        "start_tz": timed.start_tz,
        "end_utc": timed.end_utc,
        "end_tz": timed.end_tz,
        "time_precision": timed.precision,
        "origin_airport_id": record.origin_airport_id,
        "destination_airport_id": record.destination_airport_id,
        "airline_id": record.airline_id,
        "flight_number": record.flight_number,
        "aircraft_type_id": record.aircraft_type_id,
        "aircraft_registration": record.registration,
        "seat": record.seat,
        "cabin_class": record.cabin_class,
        "notes": record.notes,
    }


def _purpose_id(owner_id: int, records: list[FlightRecord]) -> int | None:
    """The owner's purpose named by every record of the group, if they agree on one."""
    names = {r.purpose.strip().lower() for r in records}
    if len(names) != 1 or "" in names:
        return None
    for purpose in Purpose.objects.filter(owner_id=owner_id, archived=False):
        if purpose.name.lower() in names:
            return purpose.pk
    return None


@dataclass
class Result:
    counts: Counter = field(default_factory=Counter)
    legs: list[Leg] = field(default_factory=list)

    def as_dict(self) -> dict:
        names = (
            "matched",
            "legs_created",
            "trips_created",
            "candidates_created",
            "added_to_trips",
            "skipped_rejected",
            "arcs_added",
            "segments_linked",
        )
        return {name: self.counts[name] for name in names}


class Grouper:
    """Runs for one user (the records' owner) inside their RLS context."""

    def __init__(self, user):
        self.user = user
        self.zones: dict[int, str] = {}
        self.result = Result()

    def pending(self) -> list[FlightRecord]:
        return list(
            FlightRecord.objects.filter(
                owner_id=self.user.pk,
                status=FlightRecord.Status.RESOLVED,
                link__isnull=True,
                origin_airport__isnull=False,
                destination_airport__isnull=False,
                date__isnull=False,
            ).select_related("origin_airport", "destination_airport")
        )

    def match_existing(self, records: list[FlightRecord]) -> list[FlightRecord]:
        """Link records to flight legs that already exist; return the rest."""
        if not records:
            return []
        linked = set(
            FlightLink.objects.filter(owner_id=self.user.pk, leg__isnull=False).values_list(
                "leg_id", flat=True
            )
        )
        pairs = {(r.origin_airport_id, r.destination_airport_id) for r in records}
        airport_q = Q()
        for origin, destination in pairs:
            airport_q |= Q(origin_airport_id=origin, destination_airport_id=destination)
        candidates = [
            leg
            for leg in Leg.objects.filter(
                airport_q, trip__owner_id=self.user.pk, mode=TravelMode.FLIGHT
            )
            .select_related("trip", "current_route", "origin_airport", "destination_airport")
            .order_by("trip_id", "sequence")
            if leg.pk not in linked
        ]
        rest = []
        for record in records:
            leg = next((g for g in candidates if leg_matches(g, record)), None)
            if leg is None:
                rest.append(record)
                continue
            candidates.remove(leg)
            if _detected_guess(leg.trip):
                # A leg trip detection guessed from a FLYING segment: the record knows the
                # flight's details (§11 step 6, D-200). Any other leg keeps its own values.
                from .matching import RECORD_FIELDS

                data = _leg_data(record, leg_times(record, self.zones))
                for name in RECORD_FIELDS:
                    setattr(leg, name, data[name])
                leg.save()
            FlightLink.objects.create(
                owner_id=self.user.pk, record=record, leg=leg, how=FlightLink.How.MATCHED
            )
            ensure_great_circle(self.user, leg)
            self.result.counts["matched"] += 1
            self.result.legs.append(leg)
        return rest

    def target_for_key(self, key: str) -> Trip | None:
        """The trip a previous run made for this key, else the trip a spreadsheet key of the
        same name stands for (§28.9): the owner's own trips only."""
        link = (
            FlightLink.objects.filter(
                owner_id=self.user.pk, record__trip_key=key, leg__isnull=False
            )
            .select_related("leg__trip")
            .first()
        )
        if link is not None and link.leg.trip.owner_id == self.user.pk:
            return link.leg.trip
        sheet = TripSheetLink.objects.filter(owner_id=self.user.pk, key=key).first()
        if sheet is not None and sheet.trip_id:
            trip = Trip.objects.filter(pk=sheet.trip_id, owner_id=self.user.pk).first()
            return trip
        return None

    def new_trip(self, records: list[FlightRecord], timed: list[Timed], *, candidate: bool):
        precision = {
            FlightRecord.DatePrecision.MONTH: DatePrecision.MONTH,
            FlightRecord.DatePrecision.YEAR: DatePrecision.YEAR,
        }.get(records[0].date_precision, DatePrecision.DAY)
        data = {
            "title": title_for(records),
            "start_date": min(r.date for r in records),
            "end_date": max(t.arr_date for t in timed),
            "date_precision": precision,
            "purpose_id": _purpose_id(self.user.pk, records),
        }
        if candidate:
            # Private until its owner confirms it: no one else sees an unreviewed guess.
            data["visibility"] = Visibility.PRIVATE
        return services.create_trip(
            self.user,
            data,
            source=Trip.Source.FLIGHT_IMPORT,
            status=Trip.Status.CANDIDATE if candidate else Trip.Status.CONFIRMED,
            in_app=False,
        )

    def add_legs(self, trip: Trip, records: list[FlightRecord], timed: list[Timed]) -> None:
        for record, times in zip(records, timed, strict=True):
            leg = services.create_leg(
                self.user,
                trip,
                "core",
                _leg_data(record, times),
                in_app=False,
                provenance={"import_batch_id": record.import_batch_id},
            )
            FlightLink.objects.create(
                owner_id=self.user.pk, record=record, leg=leg, how=FlightLink.How.CREATED
            )
            self.result.counts["legs_created"] += 1
            self.result.legs.append(leg)

    def widen(self, trip: Trip, timed: list[Timed], records: list[FlightRecord]) -> None:
        start = min([trip.start_date, *(r.date for r in records)])
        end = max([trip.end_date, *(t.arr_date for t in timed)])
        if (start, end) != (trip.start_date, trip.end_date):
            services.update_trip(
                self.user, trip, {"start_date": start, "end_date": end}, in_app=False
            )

    def run(self) -> Result:
        records = self.match_existing(self.pending())
        by_id = {r.pk: r for r in records}
        timed = {r.pk: leg_times(r, self.zones) for r in records}
        flights = [to_flight(r, timed[r.pk]) for r in records]
        for group in plan(flights):
            rows = [by_id[f.record_id] for f in group.flights]
            times = [timed[f.record_id] for f in group.flights]
            if group.kind == "key":
                trip = self.target_for_key(group.trip_key)
                if trip is None:
                    trip = self.new_trip(rows, times, candidate=False)
                    self.result.counts["trips_created"] += 1
                else:
                    self.widen(trip, times, rows)
                    self.result.counts["added_to_trips"] += 1
            else:
                mark = fingerprint(self.user.pk, group.flights)
                if RejectedCandidate.objects.filter(
                    owner_id=self.user.pk, fingerprint=mark
                ).exists():
                    self.result.counts["skipped_rejected"] += len(rows)
                    continue
                trip = self.new_trip(rows, times, candidate=True)
                Trip.objects.filter(pk=trip.pk).update(detection_fingerprint=mark)
                self.result.counts["candidates_created"] += 1
            self.add_legs(trip, rows, times)
        # Flight legs made before arcs existed (typed in the app, from a trip sheet) get theirs.
        for leg in Leg.objects.filter(
            trip__owner_id=self.user.pk,
            is_contribution=False,
            mode=TravelMode.FLIGHT,
            current_route__isnull=True,
            origin_airport__isnull=False,
            destination_airport__isnull=False,
        ).select_related("trip", "origin_airport", "destination_airport"):
            if ensure_great_circle(self.user, leg) is not None:
                self.result.counts["arcs_added"] += 1
        self.result.counts["segments_linked"] = dedupe.link_flying_segments(self.user.pk)
        return self.result


def group_flights(user) -> dict:
    """Group the user's unlinked flight records (the caller runs it as that user)."""
    return Grouper(user).run().as_dict()


def flag_changed(owner_id: int, record_ids: list[int], batch_id: int | None) -> tuple[int, int]:
    """Re-imported records that changed after they were linked: their trips get a review flag
    (rule 7); the legs stay as they are. Returns (trips flagged, changed records
    on trips that aren't the importer's).

    Only the importer's own trips are flagged. After a transfer or a join, a record's link can
    point at a leg on someone else's trip: that trip is left alone and only counted ("no longer
    your trip", as the trip-sheet import says), and the link stays (D-400)."""
    if not record_ids:
        return 0, 0
    trips: dict[int, list[int]] = defaultdict(list)
    for trip_id, record_id in FlightLink.objects.filter(
        owner_id=owner_id, record_id__in=record_ids, leg__trip__owner_id=owner_id
    ).values_list("leg__trip_id", "record_id"):
        trips[trip_id].append(record_id)
    elsewhere = (
        FlightLink.objects.filter(owner_id=owner_id, record_id__in=record_ids, leg__isnull=False)
        .exclude(leg__trip__owner_id=owner_id)
        .values("record_id")
        .distinct()
        .count()
    )
    for trip_id, ids in trips.items():
        ReviewFlag.objects.create(
            trip_id=trip_id,
            reason=ReviewFlag.Reason.SOURCE_CHANGED,
            details={"flight_records": sorted(ids), "import_batch": batch_id},
        )
    Trip.objects.filter(pk__in=list(trips), owner_id=owner_id).update(needs_review=True)
    return len(trips), elsewhere


def refresh_fingerprint(owner_id: int, trip: Trip) -> None:
    """A candidate's fingerprint from the records its legs stand for (after a split), so
    rejecting one part remembers exactly that part."""
    keys = sorted(
        FlightLink.objects.filter(owner_id=owner_id, leg__trip=trip).values_list(
            "record__row_key", flat=True
        )
    )
    if not keys:
        return
    mark = hashlib.sha256(f"flights:{owner_id}:{'|'.join(keys)}".encode()).hexdigest()
    Trip.objects.filter(pk=trip.pk).update(detection_fingerprint=mark)
    trip.detection_fingerprint = mark
