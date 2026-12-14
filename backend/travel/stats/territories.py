"""Territories visited (statistics.md §15.2, phases.md 6.2, work-order item 28, D-180).

Who counts: every person who took part, by effective participation (trip-level participants,
the leg's base set plus its per-leg overrides, PLAN.md §5.3), read from the trips tables and
never written there. Only confirmed trips count.

What counts, per level (country, state/province, US county):

- **stopped in**: a stop's place (by the codes it was geocoded with, D-170; a place geocoded
  before the boundaries were loaded is looked up now) unless it is a waypoint or it is known to
  have lasted less than `STOP_MIN_DWELL`; and a leg's ends (its stops, else for a flight its
  airports, else its saved route's first and last points), unless that end is a waypoint;
- **passed through**: everything above, the short stops and waypoints, and every territory the
  current saved route version of a non-flight leg crosses (`travel.geo.territories`). A
  flight's route is a great-circle arc nobody travelled on the ground: only its airports count.

Routes are read, never recomputed or changed (rule 5). The result is cached per trip and
person in `stats_territoryvisit` (`travel.stats.models`). `refresh_owner` recomputes, as the
trips' owner, only the trips whose inputs changed since their last computation (a fingerprint
of legs, current route versions, stops, places, participation and the boundary build), so any
edit by any path is picked up: by the nightly `territory_stats` job (`travel.core.jobs`), and
by the refresh the statistics API asks for when it sees a stale trip (`stale_owners`).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.db import connection
from django.utils import timezone

from travel.accounts.models import UserDirectory
from travel.core.choices import DatePrecision, TravelMode
from travel.geo import territories as geo_territories
from travel.geo.models import Airport
from travel.geo.reverse import area_codes
from travel.trips.models import Leg, LegParticipantOverride, Stop, Trip, TripParticipant

from .models import TerritoryVisit, TripTerritoryState

# Bump when the rules change, so every trip is recomputed by the next refresh.
ALGORITHM_VERSION = 1
STOP_MIN_DWELL = dt.timedelta(minutes=getattr(settings, "TERRITORY_STOP_MIN_DWELL_MINUTES", 30))
THROUGH = TerritoryVisit.Mode.THROUGH.value
STOPPED = TerritoryVisit.Mode.STOPPED.value
LEVELS = ("country", "region", "county")
# Trips per batch when recomputing: bounds the route query and the rows held in memory.
CHUNK = 50
# Second half of the advisory lock key is the owner id: one refresh per owner at a time.
LOCK_NAMESPACE = 0x54455252  # "TERR"

Hit = tuple[str, str]  # (level, code)


# --- Inputs ------------------------------------------------------------------------------------


@dataclass
class TripInputs:
    """Everything one trip's territories depend on, as plain values."""

    trip: Mapping[str, Any]
    legs: list[dict] = field(default_factory=list)
    stops: list[dict] = field(default_factory=list)
    people: set[int] = field(default_factory=set)  # trip-level participants
    overrides: dict[int, dict[int, bool]] = field(default_factory=dict)  # leg -> person -> on


_LEG_FIELDS = (
    "id",
    "trip_id",
    "mode",
    "current_route_id",
    "origin_stop_id",
    "destination_stop_id",
    "origin_airport_id",
    "destination_airport_id",
    "participant_scope",
    "author_id",
    "start_utc",
    "start_tz",
    "end_utc",
    "end_tz",
)
_STOP_FIELDS = (
    "id",
    "trip_id",
    "leg_id",
    "place_id",
    "kind",
    "arrive_utc",
    "depart_utc",
    "tz",
    "time_precision",
    "place__point",
    "place__country_code",
    "place__region_code",
    "place__county_geoid",
    "place__geocoded_at",
)


def load(trip_ids: Iterable[int]) -> dict[int, TripInputs]:
    """The inputs of these trips (those the current RLS context can see), in a fixed number of
    queries whatever the number of trips."""
    ids = list(trip_ids)
    inputs = {
        t["id"]: TripInputs(trip=t)
        for t in Trip.objects.filter(pk__in=ids).values("id", "owner_id", "status", "start_date")
    }
    ids = list(inputs)
    for leg in Leg.objects.filter(trip_id__in=ids).values(*_LEG_FIELDS).order_by("sequence", "id"):
        inputs[leg["trip_id"]].legs.append(leg)
    for stop in Stop.objects.filter(trip_id__in=ids).values(*_STOP_FIELDS).order_by("id"):
        inputs[stop["trip_id"]].stops.append(stop)
    for trip_id, person_id in TripParticipant.objects.filter(trip_id__in=ids).values_list(
        "trip_id", "person_id"
    ):
        inputs[trip_id].people.add(person_id)
    for trip_id, leg_id, person_id, include in LegParticipantOverride.objects.filter(
        leg__trip_id__in=ids
    ).values_list("leg__trip_id", "leg_id", "person_id", "include"):
        inputs[trip_id].overrides.setdefault(leg_id, {})[person_id] = include
    return inputs


def _author_people(inputs: Iterable[TripInputs]) -> dict[int, int | None]:
    """Each author's own person (family directory, D-76), for legs only their author was on."""
    authors = {
        leg["author_id"]
        for inp in inputs
        for leg in inp.legs
        if leg["participant_scope"] == Leg.ParticipantScope.AUTHOR
    }
    if not authors:
        return {}
    return dict(UserDirectory.objects.filter(pk__in=authors).values_list("pk", "person_id"))


def leg_people(inp: TripInputs, leg: dict, authors: dict[int, int | None]) -> set[int]:
    """Effective participants of a leg: the same rule as `travel.trips.services.participation`
    (base set: trip-level participants, or only the author's person; then the overrides)."""
    if leg["participant_scope"] == Leg.ParticipantScope.AUTHOR:
        person = authors.get(leg["author_id"])
        people = {person} if person else set()
    else:
        people = set(inp.people)
    for person_id, include in inp.overrides.get(leg["id"], {}).items():
        (people.add if include else people.discard)(person_id)
    return people


def build_marker() -> str:
    """Changes whenever the territories are rebuilt (their ids come from a sequence)."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*), coalesce(max(id), 0) FROM geo_territory")
        count, top = cursor.fetchone()
    return f"{count}:{top}"


def _plain(value: object) -> object:
    if isinstance(value, dt.datetime | dt.date):
        return value.isoformat()
    if hasattr(value, "wkt"):
        return value.wkt
    return value


def fingerprint(inp: TripInputs, authors: dict[int, int | None], marker: str) -> str:
    """A hash of everything the trip's territories depend on."""
    data = {
        "v": ALGORITHM_VERSION,
        "dwell": STOP_MIN_DWELL.total_seconds(),
        "build": marker,
        "trip": [inp.trip["status"], _plain(inp.trip["start_date"])],
        "legs": [[_plain(leg[f]) for f in _LEG_FIELDS] for leg in inp.legs],
        "stops": [[_plain(stop[f]) for f in _STOP_FIELDS] for stop in inp.stops],
        "people": sorted(inp.people),
        "overrides": sorted(
            (leg, person, include)
            for leg, people in inp.overrides.items()
            for person, include in people.items()
        ),
        "authors": sorted(
            (leg["author_id"], authors.get(leg["author_id"]))
            for leg in inp.legs
            if leg["participant_scope"] == Leg.ParticipantScope.AUTHOR
        ),
    }
    return hashlib.sha256(json.dumps(data, default=str).encode()).hexdigest()


# --- Computing ---------------------------------------------------------------------------------


def _local_date(moment: dt.datetime | None, tz: str) -> dt.date | None:
    if moment is None:
        return None
    try:
        return moment.astimezone(ZoneInfo(tz)).date() if tz else moment.date()
    except (ZoneInfoNotFoundError, ValueError):
        return moment.date()


def _hits(country: str, region: str, county: str) -> set[Hit]:
    return {
        (level, code)
        for level, code in (("country", country), ("region", region), ("county", county))
        if code
    }


class PointCodes:
    """Codes of points that have none stored (airports, route ends, places geocoded before the
    boundaries were loaded), looked up once per run."""

    def __init__(self) -> None:
        self._points: dict[tuple[float, float], set[Hit]] = {}
        self._airports: dict[int, set[Hit]] = {}

    def point(self, lon: float, lat: float) -> set[Hit]:
        key = (round(lon, 7), round(lat, 7))
        if key not in self._points:
            codes = area_codes(lon, lat)
            self._points[key] = _hits(codes.country, codes.region, codes.county)
        return self._points[key]

    def airports(self, ids: set[int]) -> None:
        missing = ids - set(self._airports)
        for airport_id, point in Airport.objects.filter(pk__in=missing).values_list("pk", "point"):
            self._airports[airport_id] = self.point(point.x, point.y)

    def airport(self, airport_id: int | None) -> set[Hit]:
        return self._airports.get(airport_id, set()) if airport_id else set()


def _stop_hits(stop: dict, codes: PointCodes) -> set[Hit]:
    if stop["place__geocoded_at"] is not None:
        return _hits(
            stop["place__country_code"], stop["place__region_code"], stop["place__county_geoid"]
        )
    point = stop["place__point"]
    return codes.point(point.x, point.y)


def _stop_counts_as_stopped(stop: dict) -> bool:
    """A waypoint is passed, not stopped at; a stop with both times known to the minute and
    shorter than the minimum dwell (a fuel stop) only passes through. Unknown times count."""
    if stop["kind"] == Stop.Kind.WAYPOINT:
        return False
    arrive, depart = stop["arrive_utc"], stop["depart_utc"]
    if arrive is None or depart is None or stop["time_precision"] != DatePrecision.EXACT:
        return True
    return depart - arrive >= STOP_MIN_DWELL


def _route_ends(route_ids: list[int]) -> dict[int, tuple[tuple[float, float], ...]]:
    """First and last point of each route version (as the caller, under RLS)."""
    if not route_ids:
        return {}
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT id,
                   ST_X(ST_StartPoint(ST_GeometryN(geom, 1))),
                   ST_Y(ST_StartPoint(ST_GeometryN(geom, 1))),
                   ST_X(ST_EndPoint(ST_GeometryN(geom, ST_NumGeometries(geom)))),
                   ST_Y(ST_EndPoint(ST_GeometryN(geom, ST_NumGeometries(geom))))
              FROM trips_route WHERE id = ANY(%s)
            """,
            [route_ids],
        )
        return {row[0]: ((row[1], row[2]), (row[3], row[4])) for row in cursor.fetchall()}


@dataclass
class _Visits:
    """(person, level, code, mode) -> [first date, last date]."""

    spans: dict[tuple[int, str, str, str], list[dt.date]] = field(default_factory=dict)

    def add(self, people: Iterable[int], hits: set[Hit], mode: str, day: dt.date) -> None:
        modes = (THROUGH, STOPPED) if mode == STOPPED else (THROUGH,)
        for person in people:
            for level, code in hits:
                for m in modes:
                    span = self.spans.setdefault((person, level, code, m), [day, day])
                    span[0], span[1] = min(span[0], day), max(span[1], day)


def compute(
    inputs: dict[int, TripInputs], authors: dict[int, int | None], codes: PointCodes
) -> list[TerritoryVisit]:
    """The territory rows of these trips (unsaved)."""
    trips = [inp for inp in inputs.values() if inp.trip["status"] == Trip.Status.CONFIRMED]
    routed = [
        leg["current_route_id"]
        for inp in trips
        for leg in inp.legs
        if leg["current_route_id"] and leg["mode"] != TravelMode.FLIGHT
    ]
    crossed = geo_territories.route_territories(routed)
    ends = _route_ends(
        [
            leg["current_route_id"]
            for inp in trips
            for leg in inp.legs
            if leg["current_route_id"]
            and leg["mode"] != TravelMode.FLIGHT
            and not (leg["origin_stop_id"] and leg["destination_stop_id"])
        ]
    )
    codes.airports(
        {
            airport
            for inp in trips
            for leg in inp.legs
            if leg["mode"] == TravelMode.FLIGHT
            for airport in (leg["origin_airport_id"], leg["destination_airport_id"])
            if airport
        }
    )
    rows: list[TerritoryVisit] = []
    for inp in trips:
        rows.extend(_trip_rows(inp, authors, codes, crossed, ends))
    return rows


def _trip_rows(inp, authors, codes, crossed, ends) -> list[TerritoryVisit]:
    trip_day = inp.trip["start_date"]
    stops = {stop["id"]: stop for stop in inp.stops}
    stop_hits = {stop_id: _stop_hits(stop, codes) for stop_id, stop in stops.items()}
    at_stop: dict[int, set[int]] = defaultdict(set)  # people at each stop besides trip-level
    visits = _Visits()

    for leg in inp.legs:
        people = leg_people(inp, leg, authors)
        start_day = _local_date(leg["start_utc"], leg["start_tz"]) or trip_day
        end_day = _local_date(leg["end_utc"], leg["end_tz"]) or start_day
        flight = leg["mode"] == TravelMode.FLIGHT
        route_ends = ends.get(leg["current_route_id"]) if not flight else None
        for index, (stop_id, airport_id, day) in enumerate(
            (
                (leg["origin_stop_id"], leg["origin_airport_id"], start_day),
                (leg["destination_stop_id"], leg["destination_airport_id"], end_day),
            )
        ):
            if flight and airport_id:
                visits.add(people, codes.airport(airport_id), STOPPED, day)
            elif stop_id in stops:
                at_stop[stop_id] |= people
                waypoint = stops[stop_id]["kind"] == Stop.Kind.WAYPOINT
                visits.add(people, stop_hits[stop_id], THROUGH if waypoint else STOPPED, day)
            elif route_ends:
                visits.add(people, codes.point(*route_ends[index]), STOPPED, day)
        if not flight and leg["current_route_id"]:
            visits.add(people, crossed.get(leg["current_route_id"], set()), THROUGH, start_day)

    for leg in inp.legs:
        for stop in inp.stops:
            if stop["leg_id"] == leg["id"]:
                at_stop[stop["id"]] |= leg_people(inp, leg, authors)
    for stop_id, stop in stops.items():
        day = (
            _local_date(stop["arrive_utc"], stop["tz"])
            or _local_date(stop["depart_utc"], stop["tz"])
            or trip_day
        )
        mode = STOPPED if _stop_counts_as_stopped(stop) else THROUGH
        visits.add(inp.people | at_stop[stop_id], stop_hits[stop_id], mode, day)

    return [
        TerritoryVisit(
            trip_id=inp.trip["id"],
            person_id=person,
            level=level,
            code=code,
            mode=mode,
            first_date=first,
            last_date=last,
        )
        for (person, level, code, mode), (first, last) in visits.spans.items()
    ]


# --- Refreshing --------------------------------------------------------------------------------


@dataclass
class RefreshResult:
    trips: int = 0  # owned trips looked at
    recomputed: int = 0
    rows: int = 0
    boundaries_missing: bool = False


def refresh_owner(owner_id: int, *, force: bool = False) -> RefreshResult:
    """Recompute the territories of the current user's own trips whose inputs changed (all of
    them with `force`). Must run inside a transaction acting as `owner_id` (a `core.jobs` body,
    the refresh task, the rebuild command): row-level security lets only a trip's owner write
    its rows."""
    result = RefreshResult()
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [LOCK_NAMESPACE, owner_id])
    if not geo_territories.is_built():
        result.boundaries_missing = True
        return result
    own = list(Trip.objects.filter(owner_id=owner_id).values_list("pk", flat=True))
    result.trips = len(own)
    inputs = load(own)
    authors = _author_people(inputs.values())
    marker = build_marker()
    prints = {trip_id: fingerprint(inp, authors, marker) for trip_id, inp in inputs.items()}
    stored = dict(
        TripTerritoryState.objects.filter(trip_id__in=list(prints)).values_list(
            "trip_id", "fingerprint"
        )
    )
    stale = [t for t in prints if force or stored.get(t) != prints[t]]
    codes = PointCodes()
    now = timezone.now()
    for start in range(0, len(stale), CHUNK):
        chunk = stale[start : start + CHUNK]
        rows = compute({t: inputs[t] for t in chunk}, authors, codes)
        TerritoryVisit.objects.filter(trip_id__in=chunk).delete()
        TerritoryVisit.objects.bulk_create(rows, batch_size=1000)
        TripTerritoryState.objects.bulk_create(
            [TripTerritoryState(trip_id=t, fingerprint=prints[t], computed_at=now) for t in chunk],
            update_conflicts=True,
            unique_fields=["trip"],
            update_fields=["fingerprint", "computed_at"],
        )
        result.recomputed += len(chunk)
        result.rows += len(rows)
    return result


def stale_owners(trip_ids: Iterable[int]) -> dict[int, int]:
    """Owners (active accounts) of these trips whose territories are out of date, with how many
    trips each: the statistics API asks their refresh. Read as the caller, who sees the same
    inputs as the owner for any trip they can see."""
    if not geo_territories.is_built():
        return {}
    inputs = load(trip_ids)
    if not inputs:
        return {}
    authors = _author_people(inputs.values())
    marker = build_marker()
    stored = dict(
        TripTerritoryState.objects.filter(trip_id__in=list(inputs)).values_list(
            "trip_id", "fingerprint"
        )
    )
    active = set(
        UserDirectory.objects.filter(
            pk__in={inp.trip["owner_id"] for inp in inputs.values()}, is_active=True
        ).values_list("pk", flat=True)
    )
    owners: dict[int, int] = defaultdict(int)
    for trip_id, inp in inputs.items():
        owner = inp.trip["owner_id"]
        if owner in active and stored.get(trip_id) != fingerprint(inp, authors, marker):
            owners[owner] += 1
    return dict(owners)
