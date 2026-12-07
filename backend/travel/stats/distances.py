"""Distances and flight statistics (statistics.md §15.3, phases.md 6.3, work-order item 29, D-210).

Read straight from the trips tables, as the caller, under row-level security: no cache. Each
request reads only the legs of the confirmed trips the caller can see that the person may have
been on, in a fixed number of queries (measured in resource-budget.md §21.8).

- **Length of a leg:** a flight's is the great-circle distance between its two airports (on the
  spheroid, so an antimeridian crossing takes the short way); any other leg's is the length of
  its **current** saved route version, `route.length_m`: `ST_Length(geom::geography)` measured
  when the version was saved (versions are immutable, a trigger refuses every UPDATE, so it
  can't go stale; measuring every geometry again per request took 14 s at the scale set's 7.5 M
  vertices against 0.12 s, D-210). Superseded versions are never read, and nothing is ever
  routed or recomputed (rule 5). A flight without both airports
  falls back to its current route (a hand-drawn line).
- **Legs without a length** (no current route, a flight without airports or route) are left out
  of every sum and counted by mode (`excluded`), never estimated as a straight line.
- **Who:** a leg counts for its effective participants (`territories.leg_people`, the same rule
  as `trips.services.participation`). The trip's owner counts only as a participant.
- **When:** the local day the leg started (its start time in its zone), else the day it ended,
  else the trip's start date.
- **Flights:** the leg's airline, aircraft type and cabin class; a blank one is filled from its
  linked flight record (item 11) when the caller can read that record (only its owner can).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass

from django.db import connection
from django.db.models import Exists, OuterRef, Q

from travel.accounts.models import Person
from travel.core import policy
from travel.core.choices import TravelMode
from travel.trips.models import Leg, LegParticipantOverride, Trip, TripParticipant

from .territories import TripInputs, _author_people, _local_date, leg_people


@dataclass(frozen=True)
class LegFacts:
    """One leg a person was on, with what the statistics need."""

    id: int
    trip_id: int
    mode: str
    vehicle_id: int | None
    day: dt.date
    distance_m: float | None  # None: left out of the sums (no current route, no airports)
    basis: str  # "great_circle", "route" or "" (no length)
    origin_airport_id: int | None
    destination_airport_id: int | None
    airline_id: int | None
    aircraft_type_id: int | None
    cabin_class: str
    flight_number: str


# The current version only (`leg.current_route_id`); superseded versions are never joined.
_LEG_SQL = """
SELECT l.id, l.trip_id, l.mode, l.vehicle_id, l.participant_scope, l.author_id,
       l.start_utc, l.start_tz, l.end_utc, l.end_tz,
       CASE WHEN l.mode = %s THEN ST_Distance(oa.point::geography, da.point::geography) END,
       r.length_m,
       l.origin_airport_id, l.destination_airport_id,
       coalesce(l.airline_id, fr.airline_id),
       coalesce(l.aircraft_type_id, fr.aircraft_type_id),
       coalesce(nullif(l.cabin_class, ''), fr.cabin_class, ''),
       l.flight_number
  FROM trips_leg l
  LEFT JOIN trips_route r ON r.id = l.current_route_id
  LEFT JOIN geo_airport oa ON oa.id = l.origin_airport_id
  LEFT JOIN geo_airport da ON da.id = l.destination_airport_id
  LEFT JOIN LATERAL (
        SELECT rec.airline_id, rec.aircraft_type_id, rec.cabin_class
          FROM flights_flightlink fl JOIN flights_flightrecord rec ON rec.id = fl.record_id
         WHERE fl.leg_id = l.id
         ORDER BY fl.id
         LIMIT 1) fr ON l.mode = %s
 WHERE l.trip_id = ANY(%s)
 ORDER BY l.trip_id, l.sequence, l.id
"""


def _candidate_trips(user, person: Person) -> list[int]:
    """Confirmed trips the caller can see that the person may have been on: a trip-level
    participant, included on a leg, or a leg only its author was on (decided per leg below)."""
    on_trip = Q(
        Exists(TripParticipant.objects.filter(trip=OuterRef("pk"), person=person))
        | Exists(
            LegParticipantOverride.objects.filter(
                leg__trip=OuterRef("pk"), person=person, include=True
            )
        )
        | Exists(
            Leg.objects.filter(trip=OuterRef("pk"), participant_scope=Leg.ParticipantScope.AUTHOR)
        )
    )
    return list(
        policy.visible_trips(user)
        .filter(status=Trip.Status.CONFIRMED)
        .filter(on_trip)
        .values_list("pk", flat=True)
    )


def person_legs(user, person: Person) -> list[LegFacts]:
    """Every leg of a confirmed trip the caller can see that the person was on."""
    ids = _candidate_trips(user, person)
    if not ids:
        return []
    inputs = {
        t["id"]: TripInputs(trip=t)
        for t in Trip.objects.filter(pk__in=ids).values("id", "owner_id", "status", "start_date")
    }
    for trip_id, person_id in TripParticipant.objects.filter(trip_id__in=ids).values_list(
        "trip_id", "person_id"
    ):
        inputs[trip_id].people.add(person_id)
    for trip_id, leg_id, person_id, include in LegParticipantOverride.objects.filter(
        leg__trip_id__in=ids
    ).values_list("leg__trip_id", "leg_id", "person_id", "include"):
        inputs[trip_id].overrides.setdefault(leg_id, {})[person_id] = include
    with connection.cursor() as cursor:
        cursor.execute(_LEG_SQL, [TravelMode.FLIGHT, TravelMode.FLIGHT, list(inputs)])
        rows = cursor.fetchall()
    legs = [
        {
            "id": row[0],
            "trip_id": row[1],
            "mode": row[2],
            "vehicle_id": row[3],
            "participant_scope": row[4],
            "author_id": row[5],
            "row": row,
        }
        for row in rows
    ]
    for leg in legs:
        inputs[leg["trip_id"]].legs.append(leg)
    authors = _author_people(inputs.values())
    out: list[LegFacts] = []
    for leg in legs:
        inp = inputs[leg["trip_id"]]
        if person.pk not in leg_people(inp, leg, authors):
            continue
        row = leg["row"]
        start_utc, start_tz, end_utc, end_tz = row[6:10]
        great_circle, route_length = row[10], row[11]
        if leg["mode"] == TravelMode.FLIGHT and great_circle is not None:
            distance, basis = float(great_circle), "great_circle"
        elif route_length is not None:
            distance, basis = float(route_length), "route"
        else:
            distance, basis = None, ""
        out.append(
            LegFacts(
                id=leg["id"],
                trip_id=leg["trip_id"],
                mode=leg["mode"],
                vehicle_id=leg["vehicle_id"],
                day=_local_date(start_utc, start_tz)
                or _local_date(end_utc, end_tz)
                or inp.trip["start_date"],
                distance_m=distance,
                basis=basis,
                origin_airport_id=row[12],
                destination_airport_id=row[13],
                airline_id=row[14],
                aircraft_type_id=row[15],
                cabin_class=row[16] or "",
                flight_number=row[17] or "",
            )
        )
    return out


def in_year(legs: Iterable[LegFacts], year: int | None) -> list[LegFacts]:
    return [leg for leg in legs if year is None or leg.day.year == year]


def years(legs: Iterable[LegFacts]) -> list[int]:
    return sorted({leg.day.year for leg in legs}, reverse=True)


# --- Summaries ---------------------------------------------------------------------------------


def _bucket(rows: dict, key, leg: LegFacts) -> None:
    entry = rows.setdefault(key, {"distance_m": 0.0, "legs": 0})
    entry["distance_m"] += leg.distance_m or 0.0
    entry["legs"] += 1


def distance_summary(
    legs: list[LegFacts], year: int | None, vehicle_key: dict[int, int | None] | None = None
) -> dict:
    """Totals by mode, by vehicle and by year. The year narrows everything but `by_year`, which
    always lists every year (the bars to pick a year from). `vehicle_key` maps a leg's vehicle
    to the row it counts in: a merged duplicate to the vehicle it was merged into, a vehicle
    the caller can't see to None (one unnamed row, item 23)."""
    chosen = in_year(legs, year)
    measured = [leg for leg in chosen if leg.distance_m is not None]
    by_mode: dict = {}
    by_vehicle: dict = {}
    by_year: dict = {}
    excluded: dict[str, int] = {}
    for leg in measured:
        _bucket(by_mode, leg.mode, leg)
        if leg.vehicle_id is not None:
            key = leg.vehicle_id if vehicle_key is None else vehicle_key.get(leg.vehicle_id)
            _bucket(by_vehicle, key, leg)
    for leg in chosen:
        if leg.distance_m is None:
            excluded[leg.mode] = excluded.get(leg.mode, 0) + 1
    for leg in legs:
        if leg.distance_m is not None:
            _bucket(by_year, leg.day.year, leg)
    return {
        "total_m": sum(leg.distance_m or 0.0 for leg in measured),
        "legs": len(measured),
        "by_mode": sorted(
            ({"mode": k, **v} for k, v in by_mode.items()), key=lambda r: -r["distance_m"]
        ),
        "by_vehicle": sorted(
            ({"vehicle_id": k, **v} for k, v in by_vehicle.items()),
            key=lambda r: -r["distance_m"],
        ),
        "by_year": sorted(({"year": k, **v} for k, v in by_year.items()), key=lambda r: -r["year"]),
        "excluded": {
            "legs": sum(excluded.values()),
            "by_mode": sorted(
                ({"mode": k, "legs": v} for k, v in excluded.items()), key=lambda r: -r["legs"]
            ),
        },
        "years": years(legs),
    }


def _count(counter: dict, key) -> None:
    counter[key] = counter.get(key, 0) + 1


def flight_summary(legs: list[LegFacts], year: int | None) -> dict:
    """Flights (legs of mode flight) the person was on: airports, airlines, aircraft types,
    routes (either direction), cabin classes, longest and shortest. Ids only; the API names
    them."""
    every = [leg for leg in legs if leg.mode == TravelMode.FLIGHT]
    flights = in_year(every, year)
    departures: dict[int, int] = {}
    arrivals: dict[int, int] = {}
    airlines: dict[int | None, int] = {}
    aircraft: dict[int | None, int] = {}
    cabins: dict[str, int] = {}
    routes: dict[tuple[int, int], dict] = {}
    for leg in flights:
        if leg.origin_airport_id:
            _count(departures, leg.origin_airport_id)
        if leg.destination_airport_id:
            _count(arrivals, leg.destination_airport_id)
        _count(airlines, leg.airline_id)
        _count(aircraft, leg.aircraft_type_id)
        _count(cabins, leg.cabin_class)
        if leg.origin_airport_id and leg.destination_airport_id:
            a, b = sorted((leg.origin_airport_id, leg.destination_airport_id))
            route = routes.setdefault((a, b), {"flights": 0, "distance_m": leg.distance_m})
            route["flights"] += 1
    measured = [leg for leg in flights if leg.distance_m is not None]
    ranked = sorted(measured, key=lambda leg: (leg.distance_m, leg.day, leg.id))
    return {
        "flights": len(flights),
        "distance_m": sum(leg.distance_m or 0.0 for leg in measured),
        "measured": len(measured),
        "departures": departures,
        "arrivals": arrivals,
        "airlines": airlines,
        "aircraft": aircraft,
        "cabins": cabins,
        "routes": routes,
        "longest": ranked[-1] if ranked else None,
        "shortest": ranked[0] if ranked else None,
        "years": years(every),
    }
