"""Statistics API (statistics.md §15.2, api.md §17, work-order item 28, D-180).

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
from travel.geo.models import Territory
from travel.trips.models import LegParticipantOverride, TripParticipant

from . import tasks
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
        for territory in Territory.objects.filter(level=level, code__in=codes).only(
            "level", "code", "name", "country_code", "region_code"
        ):
            names[(territory.level, territory.code)] = territory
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
        "person": {"id": person.pk, "display_name": person.display_name},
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
