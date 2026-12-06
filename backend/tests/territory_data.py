"""SYNTHETIC boundaries for the territory statistics tests (item 28): boxes, not real shapes.

    US  ──────────────────────────────────────────── (-125..-66, 24..50)
      US-KS (-102..-94.6, 37..40)    US-MO (-94.6..-89, 36..40.6): the state line is lon -94.6
      20173 "Synth Sedgwick" (-97.6..-97.1, 37.5..37.9) in KS
      29095 "Synth Jackson"  (-94.6..-94.1, 38.8..39.2) in MO, on the state line
    XA (-170..-150, 40..60)   lies under a trans-Pacific arc east of the antimeridian
    XJ (130..145, 30..45)     with region XJ-13 (139..140.5, 35..36)
    XZ (-10..10, 5..15)       on lon 0: what a route drawn "the long way" across ±180 would hit
    XP, XQ, XF, XU            four small countries, one per trip visibility (permission tests)

Airports: ICT in Sedgwick, HND in XJ-13.
"""

from __future__ import annotations

from types import SimpleNamespace

from django.contrib.gis.geos import MultiPolygon, Point, Polygon

from tests.helpers import as_owner
from travel.geo import territories
from travel.geo.models import Airport, Country, Region, UsCounty

WICHITA = Point(-97.3375, 37.6922, srid=4326)  # in Sedgwick, KS
KANSAS_CITY = Point(-94.4, 39.0, srid=4326)  # in Jackson, MO
COLUMBIA = Point(-92.33, 38.95, srid=4326)  # MO, no county box
SALINA = Point(-97.6, 38.8, srid=4326)  # KS, no county box
ON_STATE_LINE = Point(-94.6, 38.0, srid=4326)  # on the KS/MO line, outside both county boxes
TOKYO = Point(139.78, 35.55, srid=4326)  # in XJ-13
MID_PACIFIC_XA = Point(-160.0, 50.0, srid=4326)

SMALL_COUNTRIES = {
    "XP": (10.0, 40.0),
    "XQ": (20.0, 40.0),
    "XF": (30.0, 40.0),
    "XU": (40.0, 40.0),
}


def box(west: float, south: float, east: float, north: float) -> MultiPolygon:
    return MultiPolygon(Polygon.from_bbox((west, south, east, north)), srid=4326)


def small_country_point(code: str) -> Point:
    lon, lat = SMALL_COUNTRIES[code]
    return Point(lon + 1, lat + 1, srid=4326)


def make_world() -> SimpleNamespace:
    """Create the boundaries and airports (as the owner role) and build the territories."""
    with as_owner():
        ne_id = iter(range(9_900_001, 9_999_999))
        for code, bounds in (
            ("US", (-125, 24, -66, 50)),
            ("XA", (-170, 40, -150, 60)),
            ("XJ", (130, 30, 145, 45)),
            ("XZ", (-10, 5, 10, 15)),
        ):
            Country.objects.create(
                iso_a2=code, name=f"Synthetic {code}", geom=box(*bounds), ne_id=next(ne_id)
            )
        for code, (lon, lat) in SMALL_COUNTRIES.items():
            Country.objects.create(
                iso_a2=code,
                name=f"Synthetic {code}",
                geom=box(lon, lat, lon + 2, lat + 2),
                ne_id=next(ne_id),
            )
        for code, name, country, bounds in (
            ("US-KS", "Kansas", "US", (-102, 37, -94.6, 40)),
            ("US-MO", "Missouri", "US", (-94.6, 36, -89, 40.6)),
            ("XJ-13", "Synthetic prefecture", "XJ", (139, 35, 140.5, 36)),
        ):
            Region.objects.create(
                iso_3166_2=code,
                name=name,
                country_iso_a2=country,
                geom=box(*bounds),
                ne_id=next(ne_id),
            )
        for geoid, name, state_fips, state, bounds in (
            ("20173", "Synth Sedgwick", "20", "KS", (-97.6, 37.5, -97.1, 37.9)),
            ("29095", "Synth Jackson", "29", "MO", (-94.6, 38.8, -94.1, 39.2)),
        ):
            UsCounty.objects.create(
                geoid=geoid,
                name=name,
                name_lsad=f"{name} County",
                state_fips=state_fips,
                state_abbr=state,
                geom=box(*bounds),
            )
        airports = SimpleNamespace(
            ict=Airport.objects.create(
                ident="KICT",
                type="large_airport",
                name="Synthetic ICT",
                point=WICHITA,
                iata_code="ICT",
            ),
            hnd=Airport.objects.create(
                ident="RJTT",
                type="large_airport",
                name="Synthetic HND",
                point=TOKYO,
                iata_code="HND",
            ),
        )
        territories.build()
    return airports
