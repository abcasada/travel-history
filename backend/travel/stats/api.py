"""Statistics API (statistics.md §15.2 and §15.3, api.md §17; work-order items 28 and 29, D-180 and
D-210).

A person's distances and flights are read from the trips tables under row-level security
(`travel.stats.distances`), so they too come only from trips the caller could open.
A person's territories come from `stats_territoryvisit`, whose row-level security shows a row
only to someone who may see its trip: the counts a caller gets are exactly those of the trips
they could open, never more. Nothing here reaches public pages (permissions.md §6.5).
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from typing import Literal

from django.contrib.postgres.aggregates import ArrayAgg
from django.db import connection
from django.db.models import Exists, Max, Min, OuterRef, Q
from ninja import Field, Query, Router, Schema
from ninja.errors import HttpError

from travel.accounts.models import Person
from travel.core import policy
from travel.geo import territories as geo_territories
from travel.geo.models import AircraftType, Airline, Airport, Territory
from travel.trips.models import CabinClass, LegParticipantOverride, TripParticipant
from travel.vehicles import services as vehicle_services
from travel.vehicles.models import Vehicle

from . import distances, tasks
from .models import TerritoryVisit
from .territories import stale_owners

router = Router(tags=["stats"])

Level = Literal["country", "region", "county"]
Mode = Literal["through", "stopped"]


class TerritoryFilterIn(Schema):
    person_id: int | None = Field(None, description="whose statistics; default: your own person")
    year: int | None = Field(None, ge=1900, le=2200, description="only visits in this year")
    mode: Mode = Field("through", description="through (default) or stopped (stricter)")


class TerritoryShapesIn(TerritoryFilterIn):
    level: Level = "country"


class PersonRefOut(Schema):
    id: int
    display_name: str
    nickname: str = ""


class TerritoryCountsOut(Schema):
    country: int
    region: int
    county: int


class TerritoryOut(Schema):
    code: str = Field(description="ISO 3166-1 alpha-2, ISO 3166-2, or the county's GEOID")
    name: str
    country_code: str
    region_code: str = Field(description="a county's state (ISO 3166-2); empty otherwise")
    first_date: dt.date = Field(description="first visit (in the year, when filtered)")
    last_date: dt.date
    first_ever: dt.date = Field(description="first visit in any year")
    trip_ids: list[int]


class TerritoryStatsOut(Schema):
    person: PersonRefOut
    mode: Mode
    year: int | None
    counts: TerritoryCountsOut
    countries: list[TerritoryOut]
    regions: list[TerritoryOut]
    counties: list[TerritoryOut]
    years: list[int] = Field(description="years with any visit, for the year filter")
    pending: int = Field(description="trips whose territories are being recomputed")
    boundaries_loaded: bool


class TerritoryShapeOut(Schema):
    code: str
    name: str
    trips: int
    geometry: dict = Field(description="GeoJSON (multi)polygon, simplified for the map")


def _person(request, person_id: int | None) -> Person:
    """The person whose statistics are asked: visible to the caller, else 404."""
    user = request.user
    if not policy.is_family(user):
        raise HttpError(403, "not allowed")
    wanted = person_id if person_id is not None else user.person_id
    if wanted is None:
        raise HttpError(422, "choose a person: your account has none linked")
    person = Person.objects.filter(pk=wanted).first()
    if person is None or not policy.can_view_person(user, person):
        raise HttpError(404, "no such person")
    return person


def _visits(person: Person, mode: str, year: int | None):
    rows = TerritoryVisit.objects.filter(person=person, mode=mode)
    if year is not None:
        rows = rows.filter(
            first_date__lte=dt.date(year, 12, 31), last_date__gte=dt.date(year, 1, 1)
        )
    return rows


def _ask_refresh(request, person: Person) -> int:
    """Queue a refresh for the owners of this person's stale trips (any the caller can see,
    plus trips that still have rows for them); returns how many trips are stale."""
    on_trip = Q(
        Exists(TripParticipant.objects.filter(trip=OuterRef("pk"), person=person))
        | Exists(
            LegParticipantOverride.objects.filter(
                leg__trip=OuterRef("pk"), person=person, include=True
            )
        )
        | Exists(TerritoryVisit.objects.filter(trip=OuterRef("pk"), person=person))
    )
    trips = policy.visible_trips(request.user).filter(on_trip).values_list("pk", flat=True)
    owners = stale_owners(list(trips))
    for owner_id in owners:
        tasks.request_refresh(owner_id)
    return sum(owners.values())


def _years(person: Person, mode: str) -> list[int]:
    years: set[int] = set()
    for first, last in (
        TerritoryVisit.objects.filter(person=person, mode=mode)
        .values_list("first_date", "last_date")
        .distinct()
    ):
        years.update(range(first.year, last.year + 1))
    return sorted(years, reverse=True)


@router.get("/stats/territories", response=TerritoryStatsOut, operation_id="getTerritoryStats")
def territory_stats(request, params: Query[TerritoryFilterIn]):
    """Countries, states/provinces and US counties a person visited, with first-visit dates,
    from the trips the caller can see. Stale trips are recomputed in the background
    (`pending`); ask again shortly."""
    person = _person(request, params.person_id)
    pending = _ask_refresh(request, person)
    grouped = (
        _visits(person, params.mode, params.year)
        .values("level", "code")
        .annotate(
            first=Min("first_date"),
            last=Max("last_date"),
            trips=ArrayAgg("trip_id", distinct=True, order_by="trip_id"),
        )
    )
    ever: dict[tuple[str, str], dt.date] = {}
    if params.year is not None:
        ever = {
            (row["level"], row["code"]): row["first"]
            for row in _visits(person, params.mode, None)
            .values("level", "code")
            .annotate(first=Min("first_date"))
        }
    rows = list(grouped)
    names: dict[tuple[str, str], Territory] = {}
    codes_by_level: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        codes_by_level[row["level"]].append(row["code"])
    for level, codes in codes_by_level.items():
        for found in Territory.objects.filter(level=level, code__in=codes).only(
            "level", "code", "name", "country_code", "region_code"
        ):
            names[(found.level, found.code)] = found
    lists: dict[str, list[dict]] = {"country": [], "region": [], "county": []}
    for row in rows:
        key = (row["level"], row["code"])
        territory = names.get(key)
        lists[row["level"]].append(
            {
                "code": row["code"],
                "name": territory.name if territory else row["code"],
                "country_code": territory.country_code if territory else "",
                "region_code": territory.region_code if territory else "",
                "first_date": row["first"],
                "last_date": row["last"],
                "first_ever": ever.get(key, row["first"]),
                "trip_ids": row["trips"],
            }
        )
    for items in lists.values():
        items.sort(key=lambda item: (item["first_date"], item["name"]))
    return {
        "person": {
            "id": person.pk,
            "display_name": person.display_name,
            "nickname": person.nickname,
        },
        "mode": params.mode,
        "year": params.year,
        "counts": {level: len(items) for level, items in lists.items()},
        "countries": lists["country"],
        "regions": lists["region"],
        "counties": lists["county"],
        "years": _years(person, params.mode),
        "pending": pending,
        "boundaries_loaded": geo_territories.is_built(),
    }


@router.get(
    "/stats/territories/shapes",
    response=list[TerritoryShapeOut],
    operation_id="getTerritoryShapes",
)
def territory_shapes(request, params: Query[TerritoryShapesIn]):
    """Simplified outlines of the visited territories of one level, with the number of trips
    each was visited on: the choropleth on the statistics page's map."""
    person = _person(request, params.person_id)
    trips = dict(
        _visits(person, params.mode, params.year)
        .filter(level=params.level)
        .values("code")
        .annotate(n=ArrayAgg("trip_id", distinct=True))
        .values_list("code", "n")
    )
    if not trips:
        return []
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT code, name, ST_AsGeoJSON(display_geom, 4)::json
              FROM geo_territory
             WHERE level = %s AND code = ANY(%s) AND display_geom IS NOT NULL
             ORDER BY code
            """,
            [params.level, list(trips)],
        )
        return [
            {"code": code, "name": name, "trips": len(trips[code]), "geometry": geometry}
            for code, name, geometry in cursor.fetchall()
        ]


# --- Distances and flights (statistics.md §15.3, item 29, D-210) ------------------------------


class DistanceFilterIn(Schema):
    person_id: int | None = Field(None, description="whose statistics; default: your own person")
    year: int | None = Field(None, ge=1900, le=2200, description="only legs started in this year")


class ModeDistanceOut(Schema):
    mode: str
    distance_m: float
    legs: int


class YearDistanceOut(Schema):
    year: int
    distance_m: float
    legs: int


class VehicleDistanceOut(Schema):
    vehicle_id: int | None = Field(
        description="null: vehicles the caller can't see, together; merged ones count as the "
        "vehicle they were merged into"
    )
    name: str = Field(description="the vehicle's nickname, else year make model")
    distance_m: float
    legs: int


class ModeCountOut(Schema):
    mode: str
    legs: int


class ExcludedLegsOut(Schema):
    legs: int = Field(
        description="legs left out of the sums: no current route (flights: no airports either)"
    )
    by_mode: list[ModeCountOut]


class DistanceStatsOut(Schema):
    person: PersonRefOut
    year: int | None
    total_m: float = Field(description="metres, over the legs with a length")
    legs: int = Field(description="legs counted in total_m")
    by_mode: list[ModeDistanceOut]
    by_vehicle: list[VehicleDistanceOut] = Field(description="only legs that name a vehicle")
    by_year: list[YearDistanceOut] = Field(description="every year, whatever the year filter")
    excluded: ExcludedLegsOut
    years: list[int] = Field(description="years with any leg, for the year filter")


class AirportStatOut(Schema):
    id: int
    code: str = Field(description="IATA, else ICAO, else the OurAirports ident")
    name: str
    municipality: str
    country: str
    lon: float
    lat: float
    departures: int
    arrivals: int
    visits: int = Field(description="departures plus arrivals")


class NamedCountOut(Schema):
    id: int | None = Field(description="null: not recorded")
    name: str
    code: str
    flights: int


class CabinCountOut(Schema):
    cabin_class: str = Field(description="empty: not recorded")
    label: str
    flights: int


class FlightRouteOut(Schema):
    airports: list[str] = Field(description="the two airports' codes, alphabetically")
    distance_m: float | None
    flights: int = Field(description="flights between them, either direction")


class FlightRefOut(Schema):
    leg_id: int
    trip_id: int
    date: dt.date
    origin: str
    destination: str
    flight_number: str
    distance_m: float


class FlightStatsOut(Schema):
    person: PersonRefOut
    year: int | None
    flights: int
    distance_m: float = Field(description="great-circle metres over the flights with a length")
    measured: int = Field(description="flights counted in distance_m")
    airports: list[AirportStatOut]
    airlines: list[NamedCountOut]
    aircraft: list[NamedCountOut]
    cabin_classes: list[CabinCountOut]
    routes: list[FlightRouteOut]
    longest: FlightRefOut | None
    shortest: FlightRefOut | None
    years: list[int] = Field(description="years with any flight, for the year filter")


def _vehicle_rows(user, ids: set[int]) -> tuple[dict[int, int | None], dict[int, str]]:
    """Which row each vehicle counts in, and the names: a merged duplicate counts as the
    vehicle it was merged into (item 23), and every vehicle the caller can't see (hidden, or
    merged into a hidden one) counts in one unnamed row, so no id or name of it is shown."""
    final = vehicle_services.final_ids(ids)
    shown = {
        v.pk: str(v)
        for v in Vehicle.objects.filter(pk__in=set(final.values()))
        if policy.can_view_vehicle(user, v)
    }
    return {pk: (f if f in shown else None) for pk, f in final.items()}, shown


@router.get("/stats/distances", response=DistanceStatsOut, operation_id="getDistanceStats")
def distance_stats(request, params: Query[DistanceFilterIn]):
    """Distance travelled by a person, by mode, vehicle and year, from the confirmed trips the
    caller can see: each leg's current saved route, great-circle for flights. Legs without
    one are counted in `excluded`, never estimated."""
    person = _person(request, params.person_id)
    legs = distances.person_legs(request.user, person)
    keys, names = _vehicle_rows(request.user, {leg.vehicle_id for leg in legs if leg.vehicle_id})
    summary = distances.distance_summary(legs, params.year, keys)
    for row in summary["by_vehicle"]:
        row["name"] = names.get(row["vehicle_id"], "Vehicles you can't see")
    return {
        "person": {
            "id": person.pk,
            "display_name": person.display_name,
            "nickname": person.nickname,
        },
        "year": params.year,
        **summary,
    }


def _airport_code(airport: Airport) -> str:
    return airport.iata_code or airport.icao_code or airport.ident


@router.get("/stats/flights", response=FlightStatsOut, operation_id="getFlightStats")
def flight_stats(request, params: Query[DistanceFilterIn]):
    """A person's flights from the confirmed trips the caller can see: airports (with their
    locations, for the map), airlines, aircraft types, cabin classes, routes, the longest and
    shortest (great-circle)."""
    person = _person(request, params.person_id)
    summary = distances.flight_summary(distances.person_legs(request.user, person), params.year)
    deps, arrs = summary["departures"], summary["arrivals"]
    airport_ids = set(deps) | set(arrs)
    for ref in (summary["longest"], summary["shortest"]):
        if ref is not None:
            airport_ids |= {ref.origin_airport_id, ref.destination_airport_id} - {None}
    airports = {a.pk: a for a in Airport.objects.filter(pk__in=airport_ids)}

    def code(airport_id: int | None) -> str:
        airport = airports.get(airport_id) if airport_id else None
        return _airport_code(airport) if airport else ""

    def ref_out(leg) -> dict | None:
        if leg is None:
            return None
        return {
            "leg_id": leg.id,
            "trip_id": leg.trip_id,
            "date": leg.day,
            "origin": code(leg.origin_airport_id),
            "destination": code(leg.destination_airport_id),
            "flight_number": leg.flight_number,
            "distance_m": leg.distance_m,
        }

    airport_rows = [
        {
            "id": a.pk,
            "code": _airport_code(a),
            "name": a.name,
            "municipality": a.municipality,
            "country": a.iso_country,
            "lon": a.point.x,
            "lat": a.point.y,
            "departures": deps.get(a.pk, 0),
            "arrivals": arrs.get(a.pk, 0),
            "visits": deps.get(a.pk, 0) + arrs.get(a.pk, 0),
        }
        for a in airports.values()
        if a.pk in deps or a.pk in arrs
    ]
    airport_rows.sort(key=lambda r: (-r["visits"], r["code"]))
    airline_names = {
        a.pk: (a.name, a.iata or a.icao)
        for a in Airline.objects.filter(pk__in=[k for k in summary["airlines"] if k])
    }
    aircraft_names = {
        a.pk: (a.name, a.icao or a.iata)
        for a in AircraftType.objects.filter(pk__in=[k for k in summary["aircraft"] if k])
    }

    def named(counts: dict, names: dict) -> list[dict]:
        rows = [
            {
                "id": key,
                "name": names.get(key, ("Not recorded", ""))[0] if key else "Not recorded",
                "code": names.get(key, ("", ""))[1] if key else "",
                "flights": n,
            }
            for key, n in counts.items()
        ]
        # Unknown last, then by count.
        return sorted(rows, key=lambda r: (r["id"] is None, -r["flights"], r["name"]))

    cabin_labels = dict(CabinClass.choices)
    routes = [
        {
            "airports": sorted([code(a), code(b)]),
            "distance_m": route["distance_m"],
            "flights": route["flights"],
        }
        for (a, b), route in summary["routes"].items()
    ]
    routes.sort(key=lambda r: (-r["flights"], -(r["distance_m"] or 0)))
    return {
        "person": {
            "id": person.pk,
            "display_name": person.display_name,
            "nickname": person.nickname,
        },
        "year": params.year,
        "flights": summary["flights"],
        "distance_m": summary["distance_m"],
        "measured": summary["measured"],
        "airports": airport_rows,
        "airlines": named(summary["airlines"], airline_names),
        "aircraft": named(summary["aircraft"], aircraft_names),
        "cabin_classes": sorted(
            (
                {
                    "cabin_class": cabin,
                    "label": cabin_labels.get(cabin, "Not recorded") if cabin else "Not recorded",
                    "flights": n,
                }
                for cabin, n in summary["cabins"].items()
            ),
            key=lambda r: (r["cabin_class"] == "", -r["flights"]),
        ),
        "routes": routes,
        "longest": ref_out(summary["longest"]),
        "shortest": ref_out(summary["shortest"]),
        "years": summary["years"],
    }
