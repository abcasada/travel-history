"""Territories for the territory statistics (statistics.md §15.2, work-order item 28).

`build()` derives `geo_territory` (one row per country, state/province and US county code,
with a simplified outline for the map) and `geo_territorypiece` (the full-resolution
boundaries cut by `ST_Subdivide` into pieces of at most `PIECE_VERTICES` vertices, GiST
indexed) from the boundary tables. It runs as the owner role at the end of every
`load_boundaries` (and alone as `./dev manage build_territories`). Derived data: emptied and
refilled in one transaction; nothing references a row by id (the statistics store codes).

`route_territories(route_ids)` is the geometry-heavy question, "which territories does each
saved route cross": the route is cut into short pieces as well, so the index pairs each short
piece of line with the few boundary pieces whose boxes it touches. Measured in
resource-budget.md §21.6.
"""

from __future__ import annotations

from collections import defaultdict

from django.db import connection, transaction

PIECE_VERTICES = 128  # per boundary piece
LINE_VERTICES = 64  # per route piece
# Outline simplification for the map (degrees): roughly a pixel at the zoom each level is
# looked at, so the choropleth stays a few hundred kB.
DISPLAY_TOLERANCE = {"country": 0.02, "region": 0.01, "county": 0.002}

# (level, source table, code, name, country code, region code)
_SOURCES = (
    ("country", "geo_country", "iso_a2", "name", "iso_a2", "''"),
    ("region", "geo_region", "iso_3166_2", "name", "country_iso_a2", "''"),
    (
        "county",
        "geo_uscounty",
        "geoid",
        "coalesce(nullif(name_lsad, ''), name)",
        "'US'",
        "CASE WHEN state_abbr <> '' THEN 'US-' || state_abbr ELSE '' END",
    ),
)


def build() -> dict[str, int]:
    """Rebuild territories and their pieces; returns the territory count per level."""
    counts: dict[str, int] = {}
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("DELETE FROM geo_territorypiece")
        cursor.execute("DELETE FROM geo_territory")
        for level, table, code, name, country, region in _SOURCES:
            # Several boundary rows can share a code (a country's detached parts in Natural
            # Earth): one territory, the name of the largest part, every part's pieces.
            cursor.execute(
                f"""
                INSERT INTO geo_territory
                       (level, code, name, country_code, region_code, display_geom)
                SELECT %s, {code}, (array_agg({name} ORDER BY ST_Area(geom) DESC))[1],
                       max({country}), max({region}),
                       nullif(ST_Multi(ST_CollectionExtract(ST_Collect(
                         ST_SimplifyPreserveTopology(geom, %s)), 3)),
                         'MULTIPOLYGON EMPTY'::geometry)
                  FROM {table}
                 WHERE {code} <> '' AND {code} <> '-99'
                 GROUP BY {code}
                """,  # noqa: S608 (table and column expressions are constants above)
                [level, DISPLAY_TOLERANCE[level]],
            )
            counts[level] = cursor.rowcount
            cursor.execute(
                f"""
                INSERT INTO geo_territorypiece (territory_id, geom)
                SELECT t.id, ST_Subdivide(b.geom, %s)
                  FROM {table} b
                  JOIN geo_territory t ON t.level = %s AND t.code = b.{code}
                """,  # noqa: S608
                [PIECE_VERTICES, level],
            )
        cursor.execute("ANALYZE geo_territorypiece")
    return counts


def is_built() -> bool:
    with connection.cursor() as cursor:
        cursor.execute("SELECT EXISTS (SELECT 1 FROM geo_territorypiece)")
        return bool(cursor.fetchone()[0])


# A route stored as one line across the antimeridian (179° to -179°) would otherwise run the
# long way round the globe: a piece wider than 180° is shifted to 0..360 and split back at 180.
_ROUTE_TERRITORIES = f"""
WITH lines AS (
  SELECT r.id AS route_id, ST_Subdivide(r.geom, {LINE_VERTICES}) AS g
    FROM trips_route r
   WHERE r.id = ANY(%s)
), fixed AS (
  SELECT route_id,
         CASE WHEN ST_XMax(g) - ST_XMin(g) > 180
              THEN ST_WrapX(ST_ShiftLongitude(g), 180, -360) ELSE g END AS g
    FROM lines
)
SELECT DISTINCT f.route_id, t.level, t.code
  FROM fixed f
  JOIN geo_territorypiece p ON p.geom && f.g AND ST_Intersects(p.geom, f.g)
  JOIN geo_territory t ON t.id = p.territory_id
"""  # noqa: S608 (only a constant is interpolated)


def route_territories(route_ids: list[int]) -> dict[int, set[tuple[str, str]]]:
    """For each route version, the (level, code) of every territory its geometry touches.
    Reads the routes as the caller (row-level security applies)."""
    found: dict[int, set[tuple[str, str]]] = defaultdict(set)
    if not route_ids:
        return found
    with connection.cursor() as cursor:
        cursor.execute(_ROUTE_TERRITORIES, [list(route_ids)])
        for route_id, level, code in cursor.fetchall():
            found[route_id].add((level, code))
    return found
