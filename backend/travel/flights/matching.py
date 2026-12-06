"""Flight legs that trip detection found, matched to imported flight records (trip-detection.md
§11 step 6, flights.md §12.4; work-order item 18, D-200).

A detected flight leg (a Timeline FLYING activity, or points moving faster than a car) matches
a resolved flight record of the owner that no leg stands for yet when the record's time window
(its departure ±2 h, as `dedupe.window`; a date-only record: its local day) overlaps the leg and
the record's airports lie within 30 km of the leg's ends. The leg then takes the record's
airports, airline, flight number, aircraft, seat, cabin and notes (the great-circle route
follows from the airports); its times stay the ones the history recorded. A `FlightLink`
(`detected`) keeps the record out of later flight groupings, as any link does (D-123).

Records already linked to a leg aren't matched here: a link to an unreviewed flight candidate's
leg is taken over by trip detection with the leg itself (`travel.trips.detected`), and a link
into any other trip means the detection overlaps that trip and is dropped.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from travel.history.home_detection import metres
from travel.trips.models import Leg

from . import dedupe, grouping
from .models import FlightLink, FlightRecord

RADIUS_M = dedupe.RADIUS_M

# Leg fields a matched record supplies (never the times: the history saw the real ones).
RECORD_FIELDS = (
    "origin_airport_id",
    "destination_airport_id",
    "airline_id",
    "flight_number",
    "aircraft_type_id",
    "aircraft_registration",
    "seat",
    "cabin_class",
    "notes",
)


@dataclass(frozen=True)
class FlightEnds:
    start: dt.datetime
    end: dt.datetime
    origin: tuple[float, float]  # (lon, lat)
    destination: tuple[float, float]


def record_window(record: FlightRecord, zones: dict[int, str]) -> tuple[dt.datetime, dt.datetime]:
    timed = grouping.leg_times(record, zones)
    probe = Leg(
        start_utc=timed.start_utc,
        end_utc=timed.end_utc,
        time_precision=timed.precision,
        distance_m=metres(
            (record.origin_airport.point.x, record.origin_airport.point.y),
            (record.destination_airport.point.x, record.destination_airport.point.y),
        ),
    )
    return dedupe.window(probe)


def _near(point: tuple[float, float], airport) -> bool:
    return metres(point, (airport.point.x, airport.point.y)) <= RADIUS_M


def open_records(owner_id: int, first: dt.date, last: dt.date) -> list[FlightRecord]:
    """Resolved day-precision records of the owner between the dates that no leg stands for."""
    return list(
        FlightRecord.objects.filter(
            owner_id=owner_id,
            status=FlightRecord.Status.RESOLVED,
            link__isnull=True,
            origin_airport__isnull=False,
            destination_airport__isnull=False,
            date__gte=first - dt.timedelta(days=1),
            date__lte=last + dt.timedelta(days=1),
            date_precision=FlightRecord.DatePrecision.DAY,
        ).select_related("origin_airport", "destination_airport")
    )


def match(records: list[FlightRecord], legs: list[FlightEnds]) -> dict[int, FlightRecord]:
    """Leg index -> the record it stands for (each record at most once; the closest departure
    wins)."""
    zones: dict[int, str] = {}
    windows = {}
    for record in records:
        try:
            windows[record.pk] = record_window(record, zones)
        except (ValueError, TypeError):
            continue
    taken: set[int] = set()
    out: dict[int, FlightRecord] = {}
    for k, leg in enumerate(legs):
        best = None
        for record in records:
            span = windows.get(record.pk)
            if span is None or record.pk in taken:
                continue
            if span[1] < leg.start or span[0] > leg.end:
                continue
            if not (
                _near(leg.origin, record.origin_airport)
                and _near(leg.destination, record.destination_airport)
            ):
                continue
            gap = abs((span[0] - leg.start).total_seconds())
            if best is None or gap < best[0]:
                best = (gap, record)
        if best is not None:
            taken.add(best[1].pk)
            out[k] = best[1]
    return out


def apply(owner_id: int, leg: Leg, record: FlightRecord) -> None:
    """Give the detected leg the record's details and link the record to it."""
    data = grouping._leg_data(record, grouping.leg_times(record, {}))
    for field in RECORD_FIELDS:
        setattr(leg, field, data[field])
    leg.save()
    FlightLink.objects.create(
        owner_id=owner_id, record=record, leg=leg, how=FlightLink.How.DETECTED
    )
