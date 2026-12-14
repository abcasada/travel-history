"""Great-circle routes for flight legs (docs/design/flights.md §12.4, milestone 3.3, D-123).

A flight leg with both airports gets a route version of kind `great_circle`: 128 points along
the geodesic (PostGIS `ST_LineInterpolatePoints` on geography), stored as a MultiLineString
split at ±180° so every part stays inside lon -180..180 (stats and simplification work on it as
is). The
frontend joins the parts again and unwraps the longitudes so MapLibre draws one arc.

Saved routes are frozen (rule 5): an arc is inserted once. Only a change of the leg's airports
inserts a new version (an edit); nothing rewrites or recomputes a saved one. A leg whose current
route is of another kind (a hand-drawn line) keeps it.
"""

from __future__ import annotations

import itertools

from django.contrib.gis.geos import GEOSGeometry, LineString, MultiLineString
from django.db import connection
from django.db.models import Max
from django.utils import timezone

from travel.core.choices import TravelMode

from .models import Leg, Route
from .route_versions import _INSERT_SIMPLIFIED, SIMPLIFY_TOLERANCES
from .services import guarded_write, touch

POINTS = 128
ENGINE = "great-circle"

# The start plus 127 points at equal fractions of the geodesic: 128 points. (ST_Segmentize on
# geography halves pieces recursively, so it gives a power of two pieces, 129 points; D-123.)
_SEGMENTIZE = """
SELECT ST_AsText(ST_MakeLine(a || ARRAY(
         SELECT (d).geom FROM ST_Dump(
           ST_LineInterpolatePoints(ST_MakeLine(a, b)::geography, 1.0 / %s, false, true)::geometry
         ) d ORDER BY (d).path))),
       ST_Distance(a::geography, b::geography)
FROM (SELECT ST_SetSRID(ST_MakePoint(%s, %s), 4326) AS a,
             ST_SetSRID(ST_MakePoint(%s, %s), 4326) AS b) ends
"""


def geodesic(a: tuple[float, float], b: tuple[float, float]) -> tuple[list[list[float]], float]:
    """Points along the great circle from a to b ([lon, lat], longitudes in -180..180 as PostGIS
    returns them) and the great-circle distance in metres (on the spheroid)."""
    with connection.cursor() as cursor:
        cursor.execute(_SEGMENTIZE, [POINTS - 1, a[0], a[1], b[0], b[1]])
        wkt, distance = cursor.fetchone()
    line = GEOSGeometry(wkt)
    coords = line.coords  # type: ignore[attr-defined]  # a LineString
    return [list(c) for c in coords], float(distance or 0.0)


def unwrap(coords: list[list[float]]) -> list[list[float]]:
    """Longitudes made continuous: each step moves less than 180° (may leave -180..180)."""
    out: list[list[float]] = []
    for lon, lat in coords:
        if out:
            previous = out[-1][0]
            while lon - previous > 180:
                lon -= 360
            while lon - previous < -180:
                lon += 360
        out.append([lon, lat])
    return out


def split_antimeridian(coords: list[list[float]]) -> list[list[list[float]]]:
    """A line as parts inside -180..180: wherever the (unwrapped) line crosses ±180°, the part
    ends on the meridian and the next one starts on its other side, at the interpolated
    latitude."""
    line = unwrap(coords)
    parts: list[list[list[float]]] = []

    def world(lon: float) -> int:
        return int((lon + 180) // 360)  # which copy of the world the longitude is in

    def wrap(lon: float, copy: int) -> float:
        return lon - 360 * copy

    current = [[wrap(line[0][0], world(line[0][0])), line[0][1]]]
    for (lon1, lat1), (lon2, lat2) in itertools.pairwise(line):
        w1, w2 = world(lon1), world(lon2)
        while w1 != w2:
            step = 1 if w2 > w1 else -1
            meridian = -180 + 360 * (w1 + (1 if step > 0 else 0))
            fraction = (meridian - lon1) / (lon2 - lon1)
            lat = lat1 + fraction * (lat2 - lat1)
            current.append([180.0 if step > 0 else -180.0, lat])
            parts.append(current)
            current = [[-180.0 if step > 0 else 180.0, lat]]
            w1 += step
        current.append([wrap(lon2, w2), lat2])
    parts.append(current)
    # A part that is only a point on the meridian (the line touched it) isn't a line.
    return [p for p in parts if len(p) > 2 or (len(p) == 2 and p[0] != p[1])]


def _airport_ends(leg: Leg):
    origin, destination = leg.origin_airport, leg.destination_airport
    if origin is None or destination is None or origin.pk == destination.pk:
        return None
    return origin, destination


def _is_arc_for(route: Route, origin_id: int, destination_id: int) -> bool:
    ends = [s for s in route.sources or [] if s.get("source") == "airports"]
    return bool(ends) and (ends[0].get("origin"), ends[0].get("destination")) == (
        origin_id,
        destination_id,
    )


def ensure_great_circle(user, leg: Leg) -> Route | None:
    """Give a flight leg its great-circle route if it needs one: no current route, or a current
    arc between other airports (the airports changed). Returns the new version, else None.

    The caller may edit the leg (`policy.can_save_route_version`); RLS (`route_insert`) checks it
    again. Never touches an existing version (rule 5)."""
    if leg.mode != TravelMode.FLIGHT:
        return None
    ends = _airport_ends(leg)
    if ends is None:
        return None
    origin, destination = ends
    current = leg.current_route
    if current is not None and (
        current.kind != Route.Kind.GREAT_CIRCLE or _is_arc_for(current, origin.pk, destination.pk)
    ):
        return None
    coords, distance = geodesic(
        (origin.point.x, origin.point.y), (destination.point.x, destination.point.y)
    )
    parts = split_antimeridian(coords)
    geom = MultiLineString([LineString([tuple(p) for p in part]) for part in parts], srid=4326)
    with guarded_write():
        Leg.objects.select_for_update().filter(pk=leg.pk).first()
        latest = Route.objects.filter(leg=leg).aggregate(n=Max("version"))["n"] or 0
        route = Route.objects.create(
            leg=leg,
            version=latest + 1,
            geom=geom,
            kind=Route.Kind.GREAT_CIRCLE,
            waypoints=[
                {"lon": origin.point.x, "lat": origin.point.y, "role": "start"},
                {"lon": destination.point.x, "lat": destination.point.y, "role": "end"},
            ],
            engine=ENGINE,
            sources=[
                {
                    "source": "airports",
                    "origin": origin.pk,
                    "destination": destination.pk,
                    "points": len(coords),
                    "verified": True,
                }
            ],
            produced_at=timezone.now(),
            created_by=user,
            length_m=distance,
        )
        zooms = list(SIMPLIFY_TOLERANCES)
        with connection.cursor() as cursor:
            cursor.execute(
                _INSERT_SIMPLIFIED, [zooms, [SIMPLIFY_TOLERANCES[z] for z in zooms], route.pk]
            )
        leg.current_route = route
        leg.distance_m = distance
        leg.save(update_fields=["current_route", "distance_m", "updated_at"])
    if not leg.is_contribution:
        touch(leg.trip, in_app=False)
    return route
