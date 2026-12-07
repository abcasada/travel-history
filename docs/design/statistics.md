# Statistics and reverse geocoding

Moved from PLAN.md §15 on 2026-11-10. Section numbers (§N.M) are kept so references
like "PLAN.md §N" still resolve; the section map in PLAN.md says which file holds each §.

## 15. Statistics and reverse geocoding

All computed locally in PostGIS; no external geocoder (no Nominatim/Photon).

### 15.1 Reverse geocoding

- **Admin areas:** point-in-polygon against `country` (Natural Earth admin-0), `region`
  (admin-1) and `us_county` (Census cartographic boundaries), all GiST-indexed. The smallest
  polygon holding the point wins (enclaves); a point just off the 1:10m coastline (a beach, a
  pier) gets the nearest polygon within 2 km.
- **Place names:** among `geonames_place` rows within 25 km (cities500 plus the US populated
  places; not neighbourhoods PPLX or abandoned/historical places), the lowest
  distance / (1 + log10(1 + population)), so a city a few km farther beats the hamlet next door
  but a village beats a city more than about twice as far → "near Salina, Kansas, United
  States". The town's own admin-1 and country name it (from the gazetteer); without a town the
  label is "<region>, <country>" from the boundaries, at sea empty. A new place gets the
  codes on save (`country_code`, `region_code` ISO 3166-2, `county_geoid`, `near_geonames_id`)
  and, when it has no name, the label (item 14a-2, D-170); the stop editor shows the label as
  a suggestion for a map pick or typed coordinates (`GET /reference/reverse`); never over a
  typed name. `./dev manage geocode_places` backfills older places (idempotent; `--redo` after
  newer boundaries). Territory stats (§15.2) can read the codes from the stop's place.
- **Code:** loaders `travel/geo/boundaries.py` (`./dev manage load_boundaries`, also in
  `./dev load-reference`; pins and keys in D-112); service
  `travel.geo.reverse.reverse_geocode(lon, lat)` → country (ISO alpha-2), region (ISO 3166-2
  and its GeoNames id), county (GEOID), nearby place with distance, label. Runs as the app role
  (the `geo_` tables are read-only to it). Measured sizes and timings: resource-budget.md §21.6.
- Google place IDs from Timeline visits are stored on `place.google_place_id` (allowed to be kept
  indefinitely under Google's terms, see §26), but names come from local data.

### 15.2 Territories visited

| Count | Rule |
|---|---|
| **Through** (default) | Any saved route geometry of a leg the person was on intersects the polygon (drive/train/bus/boat/walk legs), plus stops inside it. |
| **Stopped in** (stricter) | A stop/visit inside the polygon with dwell ≥ 30 min (configurable), or a leg endpoint inside it. |
| Flights | Only the departure and arrival airports' locations count — never territory flown over. |

Per person, using effective leg participation, so family members' stats come from the same
trips. Results are cached in a `territory_visit` table (person, level, code, first date,
mode through/stopped, trip ids) rebuilt when routes or participation change.

**Built (work-order item 28, D-180).** Code: `travel/geo/territories.py` (build, route
intersection), `travel/stats/territories.py` (rules, cache refresh), `travel/stats/api.py`.

- **Territories:** `geo_territory` holds one row per code and level (country ISO alpha-2,
  region ISO 3166-2, county GEOID; the codes places carry, D-170), derived from the boundary
  tables at the end of every `load_boundaries` (or `./dev manage build_territories`); a boundary
  without a code is no territory. `geo_territorypiece` cuts the full-resolution boundaries into
  GiST-indexed pieces of ≤ 128 vertices (`ST_Subdivide`).
- **Through, from routes:** the current saved route version of each non-flight leg is cut into
  pieces of ≤ 64 vertices and joined to the boundary pieces by box (`&&`) then
  `ST_Intersects`, so a long drive is compared with a few small polygons instead of whole
  countries. A route piece wider than 180° (a line drawn across the antimeridian as one line)
  is shifted and split at ±180°, not taken the long way round. Routes are only read (rule 5).
- **Points:** a stop's place counts by its stored codes (`geocoded_at` set); a place geocoded
  before the boundaries were loaded, a flight's airports and a route's first and last points
  are looked up with `reverse.area_codes` (same smallest-polygon and 2 km rules, no town). A
  stop on a border therefore counts in exactly one territory per level.
- **Stopped in:** a stop that isn't a waypoint and didn't last less than 30 minutes (both times
  known to the minute; unknown times count; `TERRITORY_STOP_MIN_DWELL_MINUTES`), and each leg's
  ends: its stops (a waypoint end only passes through), for a flight its airports, else its
  route's first and last points. **Through** adds the short stops, waypoints and routes.
  A flight's great-circle arc never counts (only its airports, or its stops when it has no
  airports).
- **Who:** a leg counts for its effective participants (trip-level participants, or only the
  author for an author-scope leg, then the per-leg overrides: the same rule as
  `trips.services.participation`); a stop for the trip-level participants plus the people on a
  leg that starts, ends or is attached at it. The owner counts only as a participant. Only
  confirmed trips count (not flight candidates).
- **Dates:** each row has the first and last local day of that trip's visits (a stop's arrival,
  else departure, in its zone; a leg's start or end; else the trip's start date). A year
  filter keeps rows whose span overlaps the year; `first_ever` (the first visit in any year)
  shows whether a territory was new that year.
- **Cache:** `stats_territoryvisit` (per trip, person, level, code, mode; see data-model.md
  §5.8a) and `stats_tripterritorystate` (per trip: a fingerprint of everything above plus the
  territory build and the rules' version). `refresh_owner` recomputes, as the trips' owner,
  only trips whose fingerprint changed, so an edit through any code path (API, spreadsheet,
  flight grouping, a new route version, participation) is picked up without hooks in the trips
  code. It runs nightly (`territory_stats` job, `core.jobs`, 05:17 UTC), and whenever
  `GET /stats/territories` sees a stale trip it queues `stats.refresh_territories` for that
  trip's owner (`pending` in the answer; the page polls). `./dev manage rebuild_territories
  [--full] [--user]` does the same by hand; after new boundaries the next refresh recomputes
  every trip. Never copied into public snapshots (T37 decides).
- **Measured:** resource-budget.md §21.7.

### 15.3 Distances

- Miles by vehicle, by mode and by year from `route.length_m` of the **current** frozen route of
  each leg (`ST_Length(geom::geography)`), great-circle distance for flights.
- Flight stats: airports (count, map), airlines, aircraft types, routes, longest/shortest,
  cabin classes.

**Built (work-order item 29, D-210).** Code: `travel/stats/distances.py` (reading and summing),
`travel/stats/api.py` (`GET /stats/distances`, `GET /stats/flights`), page sections
`frontend/src/stats/DistanceStats.tsx` and `FlightStats.tsx`, airports layer in `StatsLayers.tsx`.

- **No cache:** each request reads the person's legs of the confirmed trips the caller can see,
  as the caller under RLS (0.3 s for 930 legs and 7.5 M road vertices; resource-budget.md §21.8).
- **Length:** a ground leg's is its current route version's `length_m` (`ST_Length(geom::geography)`
  measured when the version was saved; versions are immutable, so it never goes stale; superseded
  versions are never read). A flight's is the great-circle distance between its airports (short
  way across the antimeridian); without both airports, its current route.
- **Legs without a length** (no current route) are left out of the sums, never estimated, and
  counted by mode on the page ("3 legs have no saved route and aren't counted").
- **Who and when:** effective leg participants (`leg_people`, as §15.2; the owner only as a
  participant); the year of a leg is its local start day, else end day, else the trip's start.
  The year filter narrows everything except the by-year list.
- **Vehicles:** totals per vehicle where a leg names one (item 23, D-240): a merged duplicate
  counts as the vehicle it was merged into (chains followed), and every vehicle the caller can't
  see (hidden, or merged into a hidden one) counts in one row with `vehicle_id: null`, "Vehicles
  you can't see", so a hidden vehicle's id and name never reach the page. Rows link to the
  vehicle page.
- **Flights:** count, great-circle distance, longest/shortest, airports (departures, arrivals,
  on the map), airlines, aircraft types, cabin classes ("Not recorded" last), routes (either
  direction together). Airline, aircraft and class from the leg, a blank one filled from the
  linked flight record when the caller can read it (its owner).
- **Units:** metres in the API; miles on the page until the user picks km (preference
  `distance_unit`).
