# Data model

Moved from PLAN.md §5 on 2026-11-10. Section numbers (§N.M) are kept so references
like "PLAN.md §N" still resolve; the section map in PLAN.md says which file holds each §.

## 5. Data model

All user-owned rows carry an owner or author. All timestamps are `timestamptz` (UTC). Geometry
columns are `geometry(..., 4326)`; distance work casts to `geography`. Primary keys are `bigint`
identity except where noted. Names below are the PostgreSQL table names (Django app prefixes
omitted for readability: `trip` is `trips_trip`, etc.).

### 5.1 ERD

```mermaid
erDiagram
  USER |o--o| PERSON : "is (at most one)"
  PERSON ||--o{ HOME_PERIOD : has
  USER ||--o{ TRIP : owns
  TRIP ||--o{ LEG : "ordered legs"
  LEG ||--o{ ROUTE : "versions"
  LEG |o--o| ROUTE : "current_route"
  ROUTE ||--o{ ROUTE_SIMPLIFIED : "per zoom"
  TRIP ||--o{ TRIP_PARTICIPANT : ""
  PERSON ||--o{ TRIP_PARTICIPANT : ""
  LEG ||--o{ LEG_PARTICIPANT_OVERRIDE : "add/remove"
  PERSON ||--o{ LEG_PARTICIPANT_OVERRIDE : ""
  VEHICLE ||--o{ VEHICLE_OWNERSHIP : "ownership history"
  PERSON |o--o{ VEHICLE_OWNERSHIP : "owner (or outside owner)"
  VEHICLE ||--o| VEHICLE_PRIVATE : "plate, VIN"
  LEG }o--o| VEHICLE : uses
  LEG }o--o| AIRLINE : ""
  LEG }o--o| AIRPORT : "origin / destination"
  LEG }o--o| AIRCRAFT_TYPE : ""
  TRIP ||--o{ STOP : ""
  STOP }o--|| PLACE : at
  TRIP ||--o{ TRIP_NOTE : contributions
  TRIP ||--o{ MEDIA : contributions
  TRIP ||--o{ TRIP_TAG : ""
  TAG ||--o{ TRIP_TAG : ""
  TRIP ||--o{ TRACK_CONTRIBUTION : contributions
  USER ||--o{ IMPORT_BATCH : ""
  IMPORT_BATCH }o--|| RAW_FILE : "original bytes"
  IMPORT_BATCH ||--o{ LOCATION_POINT : ""
  IMPORT_BATCH ||--o{ TIMELINE_SEGMENT : ""
  USER ||--o{ LOCATION_POINT : "append-only"
  USER ||--o{ DEVICE_TOKEN : ""
  DEVICE_TOKEN ||--o{ LOCATION_POINT : ""
  TRIP ||--o{ REVIEW_FLAG : ""
  TRIP |o--o| PUBLIC_TRIP_SNAPSHOT : "if public"
  USER |o--o| PUBLIC_PROFILE : ""
  USER ||--o{ TRANSFER_OFFER : ""
```

### 5.2 People, users, preferences

| Table | Columns (type, notes) |
|---|---|
| `user` (custom `AbstractBaseUser`) | `email` citext unique · `display_name` · `role` enum(admin, member, viewer) · `oidc_issuer`, `oidc_sub` (unique together) · `person_id` → person, unique, nullable (a login links to at most one person) · `is_active` · `privacy_notice_ack_at` (the honesty notice, §6.7) · `onboarding_done_at` · `created_at`, `last_login` |
| `person` | `display_name` · `nickname` (optional, what the family calls them; shown as "Nickname (Full Name)" in the app and matched by pickers and the trip-sheet import; never copied into a public snapshot; accounts 0012, item 47) · `birth_year` null · `created_by` → user · `visibility` enum(family, private) default family · `notes` · `created_at`. A person is anyone who travels; most will never log in. The *managing user* of a person is its linked user if one exists, otherwise `created_by`. |
| `user_preference` | `user` · `key` · `device_class` enum(desktop, mobile, any) · `value` jsonb · unique(user, key, device_class). Holds split-pane ratio per device class, shell override, purpose→visibility defaults, detection thresholds, photo limit, privacy-zone radius. The frontend caches these in `localStorage`. |
| `purpose` | `owner` → user · `name` · `default_visibility` · `sort` · `archived`. Seeded per user: Work (private), Vacation, Family visit, Outdoors/Camping, Event, Moving, Other (participants). |

### 5.3 Trips, legs, routes, participation

| Table | Columns |
|---|---|
| `trip` | `owner` → user · `title` · `purpose` → purpose · `start_date`, `end_date` · `date_precision` enum(exact, day, month, year, approximate) · `status` enum(candidate, confirmed) · `visibility` enum(private, participants, family, public) · `public_mode` enum(unlisted, listed) null (required iff public) · `public_slug` (22-char random, unguessable; a new one on request or when the trip changes owner) · `public_description` · `public_show_times` bool false (unused: dates only, Q-11) · `privacy_zone_enabled` bool true, `privacy_zone_radius_m` int default 1000 (both unused since item 38: zones are always on with one server-wide radius, D-420) · `cover_media` → media null · `notes` (the owner's) · `photo_limit_per_contributor` int default 10 · `locked` bool (confirmed trips are locked against detection re-runs) · `needs_review` bool · `source` enum(manual, detected, flight_import, merged, sheet_import) · `detection_fingerprint` · `edited_in_app_at` · timestamps. Check: `end_date >= start_date`. |
| `leg` | `trip` · `sequence` (unique per trip, deferrable) · `mode` enum(drive, flight, train, bus, boat, walk, other) · `start_utc`, `start_tz` (IANA name), `end_utc`, `end_tz` · `time_precision` (same enum as dates; old legs may only know the day) · `origin_stop`, `destination_stop` → stop null · `origin_label`, `destination_label` · `vehicle` → vehicle null · `author` → user · `is_contribution` bool · `participant_scope` enum(trip, author) · `current_route` → route null · `distance_m` (cached from current route) · flight fields: `airline` → airline, `flight_number`, `origin_airport`, `destination_airport` → airport, `aircraft_type` → aircraft_type, `aircraft_registration`, `seat`, `cabin_class` enum(economy, premium_economy, business, first, other) · `notes` (private free text, item 14b) · `sheet_key` (trip spreadsheet identity: its label, else mode + ends + local departure date + occurrence; empty for legs made in the app, §28.9) · `source_segments` (array of timeline_segment ids) · `import_batch` → import_batch null · timestamps. IANA zones are validated against `zoneinfo`. |
| `route` | `leg` · `version` (unique per leg) · `geom` MultiLineString (one part normally; several for antimeridian-split arcs and unmatched GPS gaps) · `kind` enum(gps, map_matched, routed, hand_edited, great_circle) · `waypoints` jsonb (ordered control points: `{lon, lat, role: anchor\|via}`) · `engine` (valhalla, ors, osrm-fossgis, none) · `engine_version` · `engine_data_date` · `produced_at` · `created_by` · `source_time_range` tstzrange null (for gps/map-matched: which slice of raw points produced it) · `length_m`. **Immutable:** a trigger rejects every `UPDATE`. Editing a route inserts a new version and moves `leg.current_route`. |
| `route_simplified` | `route` · `zoom` smallint (buckets 3, 6, 9, 12) · `geom`. Built once, when the route version is inserted. |
| `trip_participant` | `trip` · `person` · `added_by` · `public_consent` bool false (§6.6) · unique(trip, person) |
| `leg_participant_override` | `leg` · `person` · `include` bool · `set_by` · unique(leg, person). Effective leg participants = base set + includes − excludes, where the base set is the trip's participants (`participant_scope = trip`) or just the author's person (`participant_scope = author`, used for a contributor's own leg such as a separate flight home). |
| `place` | `owner` · `name` · `point` · `address` · `google_place_id` · `geonames_id` · `country_code` (ISO alpha-2; from the boundaries when one holds the point), `admin1_code` (the gazetteer's or airport's own admin-1 code, shown in labels) · from local reverse geocoding on save (item 14a-2, D-170): `region_code` (ISO 3166-2), `county_geoid` (Census GEOID), `near_geonames_id` (the town the point is near; `geonames_id` means the place *is* that town), `geocoded_at` · `source` enum(manual, timeline, geocoded; geocoded = the name came from reverse geocoding). Owner-scoped reusable location. |
| `stop` | `trip` · `leg` null · `place` · `kind` enum(lodging, destination, visit, waypoint) · `arrive_utc`, `depart_utc`, `tz` · `time_precision` (same enum as dates, default exact; a date-only stop is local midnight with precision day, §28.6) · `notes` (private free text, item 14b) · `author` · `sheet_key` (as on legs: label, else place + local date + occurrence) · `import_batch` → import_batch null · `source_segment` → timeline_segment null. The place is the editor's own or already on the trip; the leg is one of the trip's (triggers, D-89). |
| `tag` / `trip_tag` | `tag(owner, name citext unique per owner, color)`; `trip_tag(trip, tag, author)` unique(trip, tag). The owner's tags are the trip's main tags; other participants' tags are attributed and filterable by person. Vehicle and purpose are never tags. |
| `trip_note` | `trip` · `author` · `body` (markdown) · `public_consent` · timestamps |
| `track_contribution` | `trip` · `author` · `time_range` · `route` → route (kind gps, built from the author's own points) · `public_consent`. A participant attaching their own GPS track to a shared trip. Item 13 stores the time range only; `route` stays null until map matching (T22) builds it, after which the range is fixed (D-89). |
| `review_flag` | `trip` · `reason` enum(source_changed, overlap, flight_unmatched, …) · `details` jsonb · `created_at` · `resolved_at`, `resolved_by` |
| `rejected_candidate` | `owner` · `fingerprint` · `time_range` · `rejected_at`. Rejected detections never resurface. |
| `transfer_offer` | `from_user` · `to_user` · `kind` enum(trip, vehicle, home_period; home periods aren't offered yet) · `object_id` · `status` enum(pending, accepted, declined, withdrawn, expired) · `batch` uuid (one bulk offer) · `summary` jsonb (what the offerer shows: a trip's title and dates, a vehicle's name) · `created_at` · `expires_at` (30 days; a pending offer past it is expired everywhere, marked lazily) · `decided_at`. One pending offer per object. Made only by `app.offer_transfers`, accepted only by `app.accept_transfer_offers` (trips 0015, D-360): the trip's owner (and purpose, by name) or the vehicle's `created_by` (and today's owner if that was a person with an account) becomes the recipient; nothing else is recomputed; one `transfer_accept` audit row. Never deleted. The Admin may also change a trip's owner directly (`app.reassign_trips`, trips 0018, item 47, D-500): the same changes without an offer, a pending offer of the trip withdrawn, one `trip_reassign` audit row. |
| `trip_duplicate_dismissal` | `owner` · `trip_a` · `trip_b` (`trip_a < trip_b`) · `created_at` · unique(owner, trip_a, trip_b). "Not the same trip": the duplicate check stops offering that pair to that user (item 34, D-320). Own-only RLS; goes with either trip. |

#### Merging and joining trips (item 34, T35, D-320; `trips` migration 0014)

The duplicate check (`travel/trips/duplicates.py`) finds confirmed trips the caller can see whose
dates overlap by at least half of the shorter trip and that share at least half of the smaller
trip's people (trip-level participants and people added to a leg), or, when either lists nobody,
have the same owner. It only offers: the trip page and the review page list the pairs with what
the caller may do, and the merge page previews the change before it happens.

Both changes are one SECURITY DEFINER function each, which locks both trips, checks the caller
(`app.can_merge_trips` / `app.can_join_trip`, the policy's rules), refuses while a transfer of
either is pending, moves rows **in place** (their ids don't change, so whatever points at a leg,
stop or photo keeps pointing at it), deletes the other trip and writes an `audit_log` row
(`trip_merge` / `trip_join`) listing every moved id and the other trip's fields.
`travel.trips.merge.TRIP_REFERENCES` (and `LEG_` / `STOP_REFERENCES`, `UNLINKED_TRIP_IDS`) says
what happens to each reference; a test compares them with PostgreSQL's foreign keys, so a new
table that points at a trip fails until it is accounted for.

| Other trip's rows | Merge (one owner's two trips) | Join (the caller's trip into someone else's) |
|---|---|---|
| legs (with every route version, overrides, map-match attempts, flight links, photo links) | moved; numbered in time order when every leg has a start, else after the survivor's | moved after the survivor's legs as their author's own legs (`is_contribution`, scope author; the trip's own legs become the joiner's); people on a leg kept only if already on the survivor; stop links cleared, the place name kept as the label |
| stops | moved | left behind (the itinerary is the survivor owner's) |
| participants | moved unless already on the survivor (then the narrower public consent); only people the merger may see | not carried (listed in the preview) |
| notes, tracks, photos, own tags | moved, authors kept; a tag the survivor has already is dropped; photos' files linked into the survivor's media folder before commit, the old folder deleted after | same; photos lose their stop; the trip's own notes become a note by the joiner |
| review flags | moved; `needs_review` carries over | dropped with the trip |
| trip-sheet links and parsed tabs | point at the survivor when they're its owner's, else cleared | cleared ("deleted in the app": later imports skip the tab, rule 7) |
| detection evidence | moved if the survivor has none, else dropped and its fingerprint remembered as rejected | dropped, fingerprint remembered |
| photo uploads in progress | repointed | repointed |
| territory cache rows | deleted with the trip; the survivor owner's refresh is queued | same |
| public snapshot (item 38) | deleted (the survivor's is rebuilt) | deleted (the survivor's is rebuilt) |

The survivor (by default the trip made first, phases.md 8.3; of two owners' trips, the one the
caller doesn't own) keeps its id, title, purpose, sharing settings and cover (else the other's).
A merge widens its dates to cover both, gives it the narrower visibility (nothing becomes more
visible than it was), appends the other trip's notes, keeps `locked`/`needs_review` if either
had them, becomes `merged` when the sources differ and counts as an in-app edit (rule 7). A join
changes none of the survivor's own fields. Routes are never recomputed (rule 5): legs keep
their versions and current route. A rolled-back merge leaves only unreferenced file links in the
survivor's folder, which the nightly photo sweep deletes.

### 5.4 Vehicles

| Table | Columns |
|---|---|
| `vehicle` | `nickname` · `year` · `make` · `model` · `trim` · `color` · `photo` → media null · `created_by` · `hidden` bool (owner hides it from family) · `is_rental` bool (quick-add) · `merged_into` → vehicle null · timestamps |
| `vehicle_private` | `vehicle` (PK) · `plate` · `plate_last4` · `vin`. Separate table so RLS can restrict it to the vehicle's managing user; the duplicate check compares `plate_last4` inside a `SECURITY DEFINER` function without revealing it. |
| `vehicle_ownership` | `vehicle` · `owner_person` → person null · `outside_owner_name` null · `outside_owner_kind` enum(rental, friend, employer, dealer, other) null · `valid_from`, `valid_to` date null (open ends) · `created_by`. `CHECK (num_nonnulls(owner_person, outside_owner_name) = 1)`. `EXCLUDE USING gist (vehicle WITH =, daterange(valid_from, valid_to, '[)') WITH &&)` → never two owners at once. A deferred constraint trigger rejects gaps between consecutive periods → exactly one owner at any time. |

Managing user of a vehicle = the account of its *current* owner person if that person has one,
otherwise `created_by`. Edit rights: managing user, plus the Admin if the Admin can see it.

**As built (item 23, D-240; `vehicles` migration 0003):**
- `valid_to` is the day the vehicle changed hands (exclusive): the next period's `valid_from`.
  Only the first period may start open, only the last may end open.
- The history is written only whole, through `app.replace_vehicle_ownership(v, periods jsonb)`
  (SECURITY DEFINER: checks the caller manages the vehicle and sees every owner person, then
  replaces the rows); the API checks the deferred continuity triggers before answering. A trigger
  lets `travel_app` write an owner person only if the caller can see them. Since D-360 and
  D-400 (vehicles 0004), neither may make another account's person today's owner or a later one:
  that account accepts a transfer offer instead.
- `plate` is stored trimmed and upper-case; `plate_last4` is its last four letters or digits (or
  typed alone when only the end is known). `app.vehicle_plate_matches(v, last4)` answers only
  true/false and false for any vehicle the caller can't see.
- Merge: `app.merge_vehicle(source, target, use_source_ownership)` moves every leg naming the
  source, repoints earlier merges, sets `merged_into`, fills the target's blank photo (and plate
  and VIN when one account manages both), optionally copies the source's history, and writes an
  `audit_log` row (`vehicle_merge`: moved leg ids, the target's replaced history). The source keeps
  its own rows. A trigger refuses deleting a vehicle that a leg names or that others were merged
  into (foreign keys would clear other people's legs).
- Rental quick-add: `is_rental`, one period owned by the company (`outside_owner_kind = rental`).

### 5.5 Raw history and imports

| Table | Columns |
|---|---|
| `raw_file` | `owner` · `original_name` · `content_type` · `size_bytes` · `sha256` (of the original bytes; unique per owner → identical re-uploads detected) · `storage_path` (relative to `/bulk/raw`) · `compression` (zstd) · `compressed_size` · `uploaded_via` enum(web, companion, api) · `uploaded_at`. Immutable (trigger). File on disk is mode 0440 and verified by decompress-and-hash after write. |
| `flight_record` | `owner` · `import_batch` · `row_key` (unique per owner: date, airports, airline, flight number, departure time + occurrence) · `content_hash` · `row_number` · `status` enum(resolved, unmatched) · `problems`, `warnings` jsonb `[{field, reason, detail}]` · template values (`trip_key`, `date` + `date_precision` enum(day, month, year), local `dep_time`/`arr_time`, `arr_date`, `from_code`/`to_code`, `airline_text`, `flight_number`, `aircraft_text`, `registration`, `seat`, `cabin_class`, `seat_type`, `purpose`, `notes`, `participants` text[]) · resolved `origin_airport`, `destination_airport`, `airline`, `aircraft_type` · timestamps. One per imported template row (D-88); raw history, own-only RLS. |
| `import_batch` | `owner` · `kind` enum(google_timeline, flights_template, myflightradar24, flighty, appintheair, tripit, jetlog, byair, gpx, trip_sheet) · `raw_file` · `status` enum(queued, processing, preview, done, duplicate, unsupported, failed, discarded) · `summary` jsonb · `error` · timestamps. A trip spreadsheet stops at `preview` until the user commits or discards it (§28.8). |
| `trip_sheet_record` | `owner` · `import_batch` · `tab_name`, `position` (unique per batch) · `key` (the trip key, normalised) · `content` jsonb (trip fields, stops, legs with resolved ids and UTC times; `null` = cell left blank) · `content_hash` (without row numbers) · `issues` jsonb `[{tab, row, column, header, field, severity, reason, message, hint, candidates}]` · `blocked` · `outcome` enum('', created, updated, identical, review, skipped) · `trip` → trip null (DB set null) · `committed_at` · `created_at`. One per parsed trip tab (§28.8); raw history, own-only RLS; a trigger keeps the parsed columns immutable (only the outcome columns change). |
| `trip_sheet_link` | `owner` · `key` (unique per owner) · `trip` → trip null (DB set null: a deleted trip is remembered, rule 7) · `last_record` → trip_sheet_record null · `applied_hash`, `applied_at` · timestamps. Own-only RLS; the trip must be the owner's own (§28.9). |
| `location_point` | `id` bigint · `owner` · `ts` · `geom` Point · `accuracy_m`, `altitude_m`, `speed_mps`, `course_deg`, `battery_pct` · `source` enum(owntracks, overland, gpslogger, colota, google_raw, google_path, gpx, other) · `device` → device_token null · `import_batch` null · `received_at` · `extra` jsonb (tracker points: `{"flags": ["implied_speed" | "reported_speed"]}` when implausible, otherwise NULL; §9.1) · `tile_key` bigint (generated: the point's Web Mercator tile at zoom 20, Morton-interleaved, `app.tile_key()`; map tiles select by key range, §14). **Append-only** (trigger rejects `UPDATE`; `DELETE` only through the owner's explicit purge). Unique (owner, source, device, ts) → duplicates dropped with `ON CONFLICT DO NOTHING`. Indexes: btree (owner, ts), btree (owner, tile_key), BRIN (ts), GiST (geom; unusable by `travel_app` under RLS, see §14). Partition by year later if it passes ~50 M rows. |
| `point_rollup` | `owner` · `level` (cell zoom 8, 10, …, 20; 0 for hour rows) · `grain` (1 UTC day, 2 UTC year, 3 UTC hour) · `period` date (the day, or 1 January) · `source` · `cell` bigint (`tile_key >> 2·(20 − level)`; the UTC hour for grain 3) · `n` > 0. **Derived** from `location_point` by statement-level INSERT/DELETE triggers in the same transaction (work-order item 5a, D-86, §14); never written by application code. Unique (owner, level, grain, cell, period, source), also the tile index. RLS `own_all` like the points. |
| `timeline_segment` | `owner` · `lineage_id` uuid (stable across versions) · `version` · `is_current` · `superseded_by` → self · `kind` enum(visit, activity, path, memory) · `start_utc`, `end_utc`, `time_range` (generated tstzrange) · `utc_offset_min` · `place_id` (Google) · `semantic_type` · `activity_type` · `probability` · `geom` (Point for visits, LineString for activities and paths) · `distance_m` · `data` jsonb (the normalized segment) · `fingerprint` (sha256 of the normalized content) · `import_batch` · `edited_in_app` bool · `seg_key` bigint (generated: the smallest Web Mercator tile holding the geometry, zoom-20 Morton prefix `<< 5 | zoom`, `app.extent_key()`; §14). Versions are append-only; only `is_current`/`superseded_by` may change (trigger whitelist). GiST (owner, time_range) via `btree_gist`; btree (owner, seg_key) for current versions. |
| `coverage_report` | `owner` · `day` · `source` · `points` · `hours_with_points` · `gap_hours` int[] · `computed_at` · unique(owner, day, source) |
| `detection_run` | `owner` · `params` jsonb · `summary` jsonb · timestamps |

Rule: trips reference time ranges of raw data (`leg.source_segments`, `route.source_time_range`,
`track_contribution.time_range`); they never copy points. Derived, simplified route geometry is
not a copy of raw points.

### 5.6 Home periods

`home_period`: `person` · `managed_by` → user · `point` null · `address` · `label` · `valid_from`,
`valid_to` date null · `from_precision`, `to_precision` · `kind` enum(home, long_stay) · `status`
enum(suggested, confirmed, rejected) · `overlap_allowed` bool (deliberately overlapping, e.g.
college plus parents' house) · `shared_with_family` bool false · `source` enum(manual, detected,
google_hint) · `evidence` jsonb.

### 5.7 Media

`media`: `trip` null · `leg` null · `stop` null · `vehicle` null · `author` · `source`
enum(local, immich) · `external_id` (Immich asset id) · `display_path`, `thumb_path` (HDD) ·
`width`, `height`, `bytes`, `sha256` · `captured_at`, `captured_tz` · `caption` ·
`public_selected` (the owner picked it for the public page) · `public_consent` (the author agrees)
· `created_at`. Follows the trip's visibility. Per-contributor-per-trip limit enforced in the app
and by a trigger.

### 5.8 Reference datasets (no RLS, read-only to the app role)

| Table | Source | Notes |
|---|---|---|
| `airport` | OurAirports `airports.csv` | all types including `closed`; `iata_code`, `icao_code`/`gps_code`, `keywords` |
| `airport_code_history` | manual + bundled + derived | `code`, `airport`, `valid_from`, `valid_to`, `source` enum(keywords, bundled, manual): resolves reassigned/closed codes by flight date; manual override |
| `airline_code_history` | bundled (`geo/data/airline_code_overrides.csv`) | `code`, `airline`, `valid_from`, `valid_to`: reused IATA airline codes by date (D-88) |
| `airline` | OpenFlights `airlines.dat` | keeps defunct (`active = N`) airlines |
| `aircraft_type` | OpenFlights `planes.dat` | name, IATA, ICAO |
| `country`, `region` | Natural Earth admin-0 / admin-1 (10m, v5.1.2) | upsert key `ne_id`; country `iso_a2` (ISO_A2_EH, empty for -99), `iso_a3`, `adm0_a3`; region `iso_3166_2`, `country_iso_a2`, `adm1_code`, `geonames_id` (gn_id); MultiPolygon, GiST (item 14a-1, D-112) |
| `us_county` | Census cartographic boundary file (2025, 500k) | GEOID (upsert key), name, NAMELSAD, state FIPS + USPS code, MultiPolygon, GiST |
| `territory`, `territory_piece` | derived from `country`, `region`, `us_county` by `build_territories` (end of every `load_boundaries`) | one row per code and level (country ISO alpha-2, region ISO 3166-2, county GEOID; boundaries without a code are left out), name, parent country/state codes, `display_geom` simplified for the map; pieces = full-resolution boundaries cut by `ST_Subdivide` (≤ 128 vertices), GiST. Rebuilt, never edited (item 28, D-180) |
| `geonames_place` | GeoNames `cities500` + US populated places below 500 (+ admin codes, copied admin-1 and country names, folded name) | city search for stops (item 14); names for stops via nearest-place lookup (14a) |
| `geonames_country`, `geonames_admin1` | GeoNames `countryInfo.txt`, `admin1CodesASCII.txt` | names shown with places |
| `dataset_version` | — | name, title, source URL, homepage, version, source commit + date, checksum (SHA-256), license + URL, attribution, row count, loaded_at |

### 5.8a Statistics caches (item 28, D-180)

| Table | Notes |
|---|---|
| `stats_territoryvisit` | derived: `trip`, `person`, `level` (country, region, county), `code`, `mode` (through, stopped; every stopped row has a through twin), `first_date`, `last_date` (local days of that trip's visits). Unique (trip, person, level, code, mode). RLS: read = `app.can_view_trip(trip)`, write = the trip's owner. Cascades with the trip and the person |
| `stats_tripterritorystate` | one per trip: `fingerprint` (hash of the legs, current route versions, stops, places, participation and the territory build) and `computed_at`; same RLS. A refresh recomputes only trips whose fingerprint changed |

### 5.9 Access, devices, integrations

| Table | Columns |
|---|---|
| `access_request` | `name` · `email` · `relationship` · `note` · `status` enum(pending, approved, rejected) · `ip_hash` · `turnstile_ok` · `invite` → invite null · `decided_by`, `decided_at` · `idp_user_id` |
| `allowlist_entry` | `email` · `role` · `created_by` · `note` |
| `invite` | `token_hash` · prefill `name`/`email`/`relationship` · `role` · `created_by` · `expires_at` · `used_at`, `used_by` |
| `device_token` | `user` · `name` · `kind` enum(owntracks, overland, gpslogger, colota, generic) · `token_prefix` (display only: `trk_` + 4 characters) · `token_hash` (sha256 hex, unique; a CHECK allows nothing else) · `created_at` · `last_used_at` · `revoked_at` · `points_received`. Only `name`, `last_used_at`, `points_received` and a first `revoked_at` may change (trigger, accounts migration 0004). |
| `push_subscription` | `user` · `endpoint` · `p256dh` · `auth` · `user_agent` · `failures` · `last_success_at` |
| `public_profile` | `user` unique · `slug` · `enabled` false · `display_name` · `bio` · `avatar` → media null (one of the user's own photos, item 39) · `allow_indexing` false · `indexing_allowed_at` null (when the owner opted in; accounts 0011, D-440) |
| `integration_setting` | `user` · `provider` (immich) · `base_url` · `credential_encrypted` (Fernet, key from env) · `enabled` · `status` · `last_checked_at` |
| `audit_log` | `actor` · `action` · `object_type`, `object_id` · `at` · `details` jsonb (admin actions, approvals, transfers, merges, permission-relevant changes) |
| `public_trip_snapshot`, `public_media_file`, `public_profile_snapshot` | Allowlisted, pre-rendered public data (§6.5). The only tables the `travel_public` role can read; written only by the SQL snapshot builder (owner role); `travel_app` can't touch them. Item 38 (D-420, `public` 0002): trip snapshot `trip_id` (key, never rendered) · `slug` · `mode` · `title` · `description` · `start_date`, `end_date`, `date_precision` · `geometry` MultiLineString (published legs, simplified, clipped by privacy zones) · `legs` [{mode, first, count}] · `stops` [{label, date, arrive_time?, depart_time?}] (times only with the trip's `public_show_times`, item 39) · `participants` [names] · `notes` [{author, body}] · `attribution` · `generated_at`; media file `id` (uuid, an HMAC of the slug and photo with the builder key since item 42d) · `snapshot` · `position` · `display_path`, `thumb_path` (never rendered) · `width`, `height`; profile snapshot `user_id` (key) · `slug` · `display_name` · `bio` · `avatar_id` (uuid, an HMAC of slug and photo; item 39) · `avatar_path` (the photo's stripped thumbnail; never rendered) · `indexable` · `trips` [{slug, title, dates}] · `generated_at`. Item 39 (D-440, `public` 0003): the line ends at zone edges are trimmed 100–300 m (keyed), builder version 2. Item 42d (D-450, `public` 0004): zones moved and widened by a keyed amount per home cell, trims keyed by zone and crossing sector, nothing published while a home of anyone on the trip has no pin, builder version 3. |
| `public_trip_state`, `public_settings` | The builder's private bookkeeping (no role but the owner reads them): per trip `dirty` (queued), `queued_at`, `built_at`, `radius_m` and `builder_version` it was built with, `failed_at`; one settings row with the privacy-zone `radius_m` in force (≥ 200, copied from `TRAVEL_PRIVACY_ZONE_RADIUS_M` at every `migrate`) and `trim_key` (32 random bytes made by the database, item 39: the secret behind the trimmed ends, the zones' moves (item 42d) and the picture's and photos' addresses; it never leaves the database). |
