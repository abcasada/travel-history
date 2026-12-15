# Travel History — Plan

> Private, self-hosted catalog of a lifetime of travel for a family. Django + GeoDjango + PostGIS
> backend, React + TypeScript + MapLibre frontend, everything in Docker on a home server.
> This index plus the files it links are the source of truth for design and progress. Keep them
> current (CLAUDE.md requires it). Read the index every session; open design docs on demand.

**Status (2026-11-19):** Phase 1 complete; phase 2 (Timeline and tracking) in progress —
milestones 2.1–2.4 done (2.4 tracker ingestion built and tested locally). Work-order item 8
(tracker exposure) is prepared: the `ingest` service runs on `127.0.0.1:8783` with the exposure
guard and production settings; the tunnel route waits for Adam's "go"
([docs/tracking/exposure.md](docs/tracking/exposure.md)). Phase 4: the trips API (T18) is done (item 13, 2026-11-19); the catalog UI's first slice (T19 session 1, item 20, 2026-11-19) lets you add, view and edit trips with legs, stops and people, on the map; patterns in [docs/design/frontend-patterns.md](docs/design/frontend-patterns.md). Milestone 4.1 (item 17, 2026-11-18): self-hosted Valhalla 3.9.1 with Kansas tiles runs as its own compose project on the `valhalla` network ([docs/valhalla.md](docs/valhalla.md)); routing proxy and manual routed legs done (item 25, 2026-11-19: Valhalla in Kansas, ORS once `ORS_API_KEY` is set, FOSSGIS fallback; D-92); drag-to-reshape editor core (item 26, gpx.studio port, D-93). Work now follows the
orchestrated work order in [docs/ROADMAP.md](docs/ROADMAP.md) (process:
[docs/ORCHESTRATION.md](docs/ORCHESTRATION.md)). Family go-live slice: the production stack
runs separately from dev (item 40a, 2026-11-19: `./dev prod …`, web on `127.0.0.1:8784`, not
exposed; [docs/production.md](docs/production.md), D-96); the copy of the real data from dev
into production is built and rehearsed (item 40b, `./dev prod import-from-dev`, D-97); the
Authentik sign-in and the handover commands are built (item 40c-1, D-103, D-104; deployed in 40c-2);
41a's go-live review fixes are in (item 42a, D-107 to D-111), with their follow-ups (item 43b:
the SPA's silent re-sign-in, lane image tags; D-120, D-121). The trip page is complete (item 21b,
D-113: tags, notes, per-leg people, consent, participants' own legs, flight details; /tags,
/purposes, /people pages).

| Phase | Status | Detail |
|---|---|---|
| 0 Adam (exports, backup key, NAS) | ⛔ waiting on Adam | [phases](docs/design/phases.md) |
| 1 Skeleton | ✅ 2026-10-20 | [phases](docs/design/phases.md) |
| 2 Timeline and tracking | 🔄 2.1–2.4 done | [phases](docs/design/phases.md) |
| 3 Flights | 🔄 3.1–3.4 done (synthetic) | [phases](docs/design/phases.md) |
| 4 Catalog · 5 Routes · 6 Statistics | ⏳ (4: trips API done, T18; catalog UI first slice, T19; 4.1 Valhalla Kansas done; 5.1 routing proxy, 5.2 manual routed legs and 5.3 drag editor core done; 6.1 boundaries and 6.2 territories done) | [phases](docs/design/phases.md) |
| 7 Mobile and photos · 8 Family and public · 9 Android · 10 Later | ⏳ | [phases](docs/design/phases.md) |

## Section map

The old PLAN.md section numbers are kept inside each file, so a reference like "PLAN.md §6.3"
means §6.3 in the file below.

| § | Topic | File |
|---|---|---|
| 1 | Prior-art evaluation | [docs/research/prior-art.md](docs/research/prior-art.md) |
| 2 | Host and environment | [docs/design/host.md](docs/design/host.md) |
| 3 | Architecture | [docs/design/architecture.md](docs/design/architecture.md) |
| 4 | Stack and libraries | [docs/design/stack.md](docs/design/stack.md) |
| 5 | Data model | [docs/design/data-model.md](docs/design/data-model.md) |
| 6 | Permissions and visibility (matrix §6.3, public pages §6.5) | [docs/design/permissions.md](docs/design/permissions.md) |
| 7 | Auth, access requests, email, push | [docs/design/auth.md](docs/design/auth.md) |
| 8 | Google Timeline import | [docs/design/timeline-import.md](docs/design/timeline-import.md) |
| 9 | Live location tracking | [docs/design/tracking.md](docs/design/tracking.md) |
| 10 | Home history | [docs/design/home-history.md](docs/design/home-history.md) |
| 11 | Trip auto-detection | [docs/design/trip-detection.md](docs/design/trip-detection.md) |
| 12 | Flights | [docs/design/flights.md](docs/design/flights.md) |
| 13 | Routing, map matching, Valhalla | [docs/design/routing.md](docs/design/routing.md) |
| 14 | Map rendering | [docs/design/map-rendering.md](docs/design/map-rendering.md) |
| 15 | Statistics and reverse geocoding | [docs/design/statistics.md](docs/design/statistics.md) |
| 16 | Photos and Immich | [docs/design/photos.md](docs/design/photos.md) |
| 17 | API outline | [docs/design/api.md](docs/design/api.md) |
| 18 | UI layouts and keyboard shortcuts | [docs/design/ui.md](docs/design/ui.md) |
| 19 | Android companion and desktop wrapper | [docs/design/android-desktop.md](docs/design/android-desktop.md) |
| 20 | Threat model | [docs/design/threat-model.md](docs/design/threat-model.md) |
| 21 | Resource budget | [docs/design/resource-budget.md](docs/design/resource-budget.md) |
| 22 | Backup, restore, export | [docs/design/backup.md](docs/design/backup.md) |
| 23 | Phases, milestones, acceptance criteria | [docs/design/phases.md](docs/design/phases.md) |
| 24 | Decisions log (full text and reasoning) | [docs/decisions.md](docs/decisions.md) |
| 25 | Open questions | below, in this file |
| 26 | External facts register | [docs/research/facts-register.md](docs/research/facts-register.md) |
| 27 | Licenses and attributions | [docs/design/licenses.md](docs/design/licenses.md) |
| 28 | Trip spreadsheet import (design; template in docs/trips/) | [docs/design/trip-sheet.md](docs/design/trip-sheet.md) |

Frontend conventions: [docs/design/frontend-patterns.md](docs/design/frontend-patterns.md) (pages, data, forms, errors, map layers, tests). Other guides: [the production stack](docs/production.md), [backups to the NAS](docs/backup-nas.md), [restore](docs/restore.md),
[Timeline export](docs/timeline-export.md), [self-hosted basemap](docs/basemap.md); research notes in `docs/research/` (read only when needed).

## Decisions (one line each; full text and reasoning in [docs/decisions.md](docs/decisions.md))

🔒 = locked by the brief. Changes need Adam's approval.

- D-01 Build fresh; don't fork AdventureLog 🔒
- D-02 Django + GeoDjango on PostgreSQL + PostGIS 🔒
- D-03 PostgreSQL-backed job queue, no Redis 🔒
- D-04 Procrastinate as the queue
- D-05 Django Ninja instead of DRF
- D-06 TypeScript 6.0 for now (not 7)
- D-07 Authlib for OIDC login; joserfc for bearer tokens
- D-08 Dev OIDC provider: mock-oauth2-server
- D-09 Push: Web Push (VAPID) via the PWA, email fallback, ntfy optional
- D-10 Own PostgreSQL-backed rate limiter
- D-11 Email: Resend recommended; Mailpit in dev
- D-12 Raw points as vector tiles via `ST_AsMVT` in Django 🔒
- D-13 Hosted OpenFreeMap basemap; style URL configurable 🔒
- D-14 Drag-to-reshape = port of gpx.studio anchor routing (MIT)
- D-15 Routing chain Valhalla → ORS → FOSSGIS OSRM via a backend proxy 🔒
- D-16 Google routing excluded 🔒
- D-17 Only the owner deletes a trip; Admin can edit but not delete
- D-18 React + TS + MapLibre; one codebase, desktop and mobile shells 🔒
- D-19 Desktop = installable PWA; platform features behind adapters 🔒
- D-20 Offline reverse geocoding in PostGIS, no Nominatim/Photon 🔒
- D-21 Managing user decides public consent for persons without accounts
- D-22 Contributor legs use `participant_scope = author`
- D-23 RLS design: owner/app/public roles, transaction-local `app.user_id`, tests as `travel_app`
- D-24 Public pages read only snapshot tables via `travel_public`
- D-25 Privacy zones clip every route portion inside a home buffer
- D-26 Desktop wrapper later: Tauri 2 over Electron
- D-27 Viewer role is read-only
- D-28 Exposure: dev `127.0.0.1:8780` plus the LAN address; production web `127.0.0.1:8784` only (amended by D-96)
- D-29 Valhalla in `valhalla/` as its own compose project
- D-30 Backups encrypted with age; private key offline; NAS pulls
- D-31 Python 3.13
- D-32 PostgreSQL 18 + PostGIS 3.6
- D-33 Resumable chunked uploads (32 MB chunks)
- D-34 Basic photos stored only as metadata-free re-encodes
- D-35 GitHub repo stays public; everything committed is public-safe
- D-36 Leg mode shown on public maps (line styling only)
- D-37 gitleaks for the pre-commit scan, in Docker
- D-38 Parser handles Android and iOS Timeline; iOS unverified
- D-39 Reassigned/closed airport codes resolved by date
- D-40 Road snapping with Valhalla map matching 🔒
- D-41 Mode detection reimplemented from ideas, user-correctable
- D-42 Android companion: AppAuth + UIDT/WorkManager uploads (AppAuth deferred: upload tokens pair it, D-310)
- D-43 No open-source license yet (superseded by D-80)
- D-44 Postgres runs as uid 999; other containers as the host user
- D-45 Table grants applied by one module after every migrate
- D-46 Dev stack = compose.yaml + compose.dev.yaml; tests in a tools container
- D-47 Route geometry is a MultiLineString
- D-48 `location_point.device`/`.import_batch` use PROTECT
- D-49 Integrity triggers for immutable routes, raw files, points, segment versions, vehicle ownership
- D-50 All foreign keys use database-level `on_delete`
- D-51 Narrow system contexts (`app.ctx`): auth, ingest, public_form, transfer
- D-52 `INSERT … RETURNING` read-back limited to the current transaction's rows
- D-53 Deactivated users have no access; Admin can't change own role
- D-54 New accounts are Members; first Admin set via `set_role`
- D-55 Bearer tokens only for accounts created at a web sign-in
- D-56 Login wall = deny-by-default path allowlist
- D-57 Dev only: OIDC back-channel to the mock provider's internal address
- D-58 Re-auth freshness from `auth_time`; 10 s provider timeouts
- D-59 SPA under `/app/`; `/` is the public landing page
- D-60 Own small shortcut adapter instead of tinykeys
- D-61 MapLibre worker bundled explicitly
- D-62 Typed client generated by orval from the OpenAPI schema
- D-63 Browser smoke test: headless Chrome + playwright-core
- D-64 Backup container: daily pg_dump → zstd → age at 03:30
- D-65 Upload protocol: create → ordered checksummed chunks → complete
- D-66 Formats without an importer are archived as `unsupported`
- D-67 Wipe synthetic dev data before the first real import
- D-68 Re-import matching key and per-chunk diffing
- D-69 iOS path points sharing a timestamp spread by 1 s
- D-70 Google HOME/WORK labels stored as `PlaceHint` rows
- D-71 Dev worker under watchfiles; `rerun_import` command
- D-72 Account privacy: family sees only display names; email/OIDC subject self + Admin only
- D-73 Before go-live, only tracker ingestion paths are public
- D-74 Build method: orchestrator at Opus high + Opus subagents
- D-75 Orchestrator owns the roadmap; scope/decision changes need Adam
- D-76 D-72 enforced by a row policy on `accounts_user` + a `security_barrier` directory view (names, person link, active flag), not column grants
- D-77 Rate limiter: atomic upsert on a dedicated autocommit connection, HMAC keys, hourly cleanup
- D-78 Base images pinned to exact version + digest (≥ 14 days old)
- D-79 `./dev test-quick` skips `slow` tests; `./dev test` runs all
- D-80 MIT license
- D-81 Trips API: 404 for invisible, 403 for forbidden; removing a participant clears their leg overrides; sharing settings to core editors only; reference guards
- D-82 Tracker ingestion: plain views, strict whole-request validation, flags in `extra`, per-token + per-address limits, Member-only point inserts with the owner's live token, tokens stripped from requests and logs
- D-83 History tiles under RLS: InitPlan `is_family()` + Morton `tile_key` index
- D-84 Bulk storage temporarily on the SSD (`var/bulk`) until the HDD is replaced
- D-85 Tracker exposure: tracker-only `ingest` service on `127.0.0.1:8783` behind the tunnel; app-level public-host guard (404 except ingest paths; DEBUG answers nothing); production settings enforced at startup
- D-86 History map at scale: trigger-maintained per-day/per-year point roll-up (RLS), quadtree `seg_key` for segments, dense segment tiles merged instead of truncated
- D-88 Flight imports: pinned reference downloads, bundled code overrides, user-owned `flight_record` staging table, CLI import under RLS (pending Adam)
- D-87 Cross-user periodic jobs: `app.job_user_ids` enumerator (ids of active users, `jobs` context only), one RLS transaction per user, failures isolated, advisory run lock; first job `stale_uploads`
- D-89 Rest of the trips API: contributions editable by their author only while on the trip; the trip owner may delete a removed participant's contributions (Q-16); stop places own or already on the trip; all-or-nothing bulk edit; hidden vehicles filter like missing ones; merge left to T35 (pending Adam)
- D-90 Catalog UI architecture: URL as state, generated hooks only, no form library, trip map from `GET /trips/map` until routes exist, stops by map/airport/coordinates, "Add me" creates the own person (pending Adam)
- D-91 Valhalla: own build script on the pinned 3.9.1 image (non-root, generic User-Agent, md5 check, atomic `current` switch), Kansas coverage polygon with the Missouri corner cut, no default speeds; dev web `DB_CONN_MAX_AGE=0` (pending Adam)
- D-92 Routing proxy: "no route" ends the chain; ORS/FOSSGIS limits server-wide; per-user proposal cache under RLS; saving uses the server's cached proposal, stores attribution and simplified copies; road modes only
- D-93 Drag editor saves pieces: cached proposals, own versions, validated drawn points; `hand_edited` with per-source provenance (pending Adam)
- D-94 GeoNames gazetteer: cities500 + US populated places, pinned snapshot + SHA-256 (cache is the pin, `--latest` re-pins); prefix search on folded names by population; city picker suggests stop name and zone
- D-95 Trip spreadsheet: one trip per `.xlsx` tab; trip block, stops header, legs header found by content; legs cite stops by row number, label or `=ROW()`; places never guessed; preview before commit; re-import by trip key, never deletes by absence (pending Adam)
- D-96 Production stack: own compose project, DB and `.env.prod` beside the repo; deployed only from pushed `main` via a release directory, images tagged by commit; §7.7 enforced at startup; trips.* redirects to travel.*; dev never answers a public name (pending Adam)
- D-98 Parallel lanes: up to two builders at once (three after Ryzen) in git worktrees with own compose projects, disjoint footprints, at most one migration/API item at a time; real-data and prod items run alone; the orchestrator merges serially
- D-99 Lane isolation (P1): `./dev lane new|rm`, `.env` from `.env.example`, project `travel-history-lane-<item>`, ports 8800+/5180+ (8790 taken), only `var/bulk/reference` copied, prod/restore-test/valhalla control refused in worktrees, hook scans worktrees
- D-100 Identical trip-sheet bytes: shown again only while their preview is open, else parsed again
- D-101 Trip-sheet commit: `seen` (trip_updated_at from the preview, 409 if stale) and per-tab record-id lists create_people / recreate / remove_missing
- D-102 Trip-sheet writes: services with `in_app=False` (no edited_in_app_at), places reused by id/coords + name, blank dates only widen, people/tags only added, hash without row numbers
- D-103 Authentik sign-in: issuer, `travel-users` list and `amr` second factor (G-5; `mfa` or passkey) checked before any account; confidential client required; HTTPS redirect in own middleware so plain HTTP on localhost (G-4's SSH port-forward) is served
- D-104 Go-live commands `rebind_identity` (G-3) and `link_person`: owner role, ids only (never email), dry run unless `--execute`, one transaction, audit log; refuse every other case
- D-105 Go-live: travel.* and trips.* routes to production `web` (8784), tracker path rule retired, `ingest` stays stopped; scope flip last; `./dev golive-smoke local` (throwaway, scope `all`) and through Cloudflare
- D-106 Drag editor polish: expired proposals re-proposed (verified only if the same line comes back), anchor popup, touch (hold the line to grab), `Route.sources` in the version list
- D-107 Go-live edge hardening: CSP/X-Frame-Options wrap WhiteNoise, per-endpoint body limits (2.5 MiB default), no docs/schema in production, provider errors = no user, tunnel Host must be public, scope `all` needs the provider
- D-108 Access ends with the provider: sessions re-checked through Authentik hourly in production, refused sign-ins end the session, bearer tokens checked for the group each request, `deactivate_account` (owner role, dry run, audited)
- D-109 No trip becomes public before T37: 422 on create, edit, bulk; services refuse it everywhere else
- D-110 e2e leftovers: dev copy and `e2e_cleanup` remove E2E persons, e2e tags and SYNTHETIC trip-sheet batches (by workbook title); raw files kept
- D-111 Base digests refreshed; builds run `apt-get upgrade` (Debian security updates); CPU smoke passed (amends D-78)
- D-112 Boundaries + offline reverse geocoding: Natural Earth v5.1.2 (commit + SHA-256) and Census 2025 counties (URL + SHA-256), upsert by `ne_id`/GEOID, polygons repaired; "near <town>, <its state>, <its country>" within 25 km by distance / log population
- D-113 Trip page API (21b): `TripStatus` enum, `PATCH /persons` (managing Member or Admin; Viewers never, RLS too), own purposes created/edited/archived (never public), `GET /reference/airlines`, airline/airport codes on legs
- D-120 After the hourly re-check's 401 the SPA goes straight to sign-in and back to the same page, at most once a minute per tab; other 401s keep the Sign in screen
- D-121 Lane builds tag every image `lane-<item>` (backup included); the main checkout's tags and rendered config unchanged (amends D-98)
- D-122 After the hourly re-check falls due, writes still land for a grace of the interval (at most an hour) and reads start the sign-in with the session kept; past it every request ends the session. Removal from travel-users: reads end within 1 h, writes within 2 h (amends D-108, D-120)
- D-123 Flights → trips (item 11): `flight_link` per record; match existing flight legs first; trip_key → confirmed trip, else private candidates (36 h connections, return within 60 days) reviewed on /flights (confirm/split/reject); every flight leg gets a frozen 128-point great-circle route split at ±180°; Timeline FLYING segments (±2 h, ≤ 30 km) link to the leg
- D-130 PWA: the service worker precaches the shell only (no API or tile caching, scope `/app/`, 401s and sign-in untouched); offline reload shows "You're offline"; updates apply at launch, else a Reload banner (prompt mode); install entry in the account menu; e2e PWA check on a build ([docs/pwa.md](docs/pwa.md))
- D-131 Forms with unsaved input hold the re-check redirect until saved or discarded (a registry in `auth/unsaved.ts`); past the grace the save is refused, the input stays and a notice offers sign-in in a new tab (amends D-120)
- D-140 Daily coverage + bake-off (item 12): rows per local day and source plus `google`/`tracking` groups; zone = home period → points → account `time_zone` → UTC; hours counted from local midnight (23/25 on DST days); `hours_covered` counts stationary stretches and Google segments; nightly job (last 4 days), post-import refresh, `coverage_backfill` (10 years in ~11 s); /app/history/bakeoff with the ≥ 95 %-of-days rule; trip comparison waits for item 22
- D-150 Mobile tabs are Map / Trips / History / Me (Me = the account menu as a page; each tab remembers its page); who went is edited on the trip page; safe-area insets and 44 px touch targets in the mobile shell
- D-160 Home periods (item 15): night-location detection per §10.1 (gazetteer zones, dwell-weighted clusters, 28-night/60 %/21-night runs, long stays inside homes), nightly + post-import + on request; only open detected suggestions are ever rewritten; rejected ones stay suppressed; overlaps refused within a kind unless both allow, gaps reported; Viewers write none (history 0016); confirmed own homes refresh coverage zones
- D-170 Offline stop names (14a-2): new places get country (Natural Earth), `region_code` (ISO 3166-2), county GEOID and `near_geonames_id` on save; unnamed ones get "near <town>, …"; `GET /reference/reverse`; the stop editor suggests the name for a map pick or coordinates; `geocode_places` backfill (idempotent, never renames)
- D-180 Territory stats (item 28): `stats` app caches per trip and person (read = can see the trip, write = owner only); routes ∩ subdivided boundary pieces; flights count only airports; stops by place codes, 30-min dwell for "stopped in"; fingerprint refresh (nightly job + on read, as the owner); /app/stats in both shells (mobile: Me → Statistics)
- D-190 Homes page (item 16): `/homes` from the account menu / Me tab; suggestions with evidence (Confirm / Edit / Reject), a timeline with gaps and overlaps, Detect again; manual entry by town search + draggable pin, dates with precision (a year or month covers all of it) or open; 409 overlaps offer "Allow the overlap"; pins only on /homes, never in URLs or storage; no API change
- D-200 Trip detection (item 18): confirmed homes/long stays as the reference; excursions end only at a real return; nights located (§10.3) or inferred; overnight and day trips; Timeline or point-based legs and stops; flight records matched and flight candidates absorbed; §11 fingerprints; unreviewed candidates rebuilt in place, protected trips only flagged once per history change; confirm locks; candidates owner-only whatever their visibility (RLS + policy); `detection` context guard; job 04:07 UTC + runs after imports and home changes; `/review/*` API
- D-210 Distance and flight stats (item 29): no cache, read under RLS per request; current route's stored length (ST_Length at save), great circle for flights; legs without a route excluded and counted; per person by leg participation; miles by default, `distance_unit` preference; airports on the stats map
- D-220 Basic photos (item 31): chunked photo uploads on a session of their own (`PhotoUpload`), worker re-encode to clean WebP (2048 px display, 400 px thumb) from bare pixels, original deleted; 40 MiB / 64 MP limits, per-contributor limit counts uploads in progress; capture time with the camera's offset, else the trip's zone; `/media/{id}/thumb|display` private through the trip's visibility; `PUT /trips/{id}/cover` (core editors); `photo_sweep` job 03:29 UTC
- D-230 Review queue (item 19): `/review` lists every candidate with plain-words evidence and a map preview; keys a / r r / m / Shift+M / s / j k / o, then t / u / 1-7 on what was accepted; the same page as buttons on phones (History tab); flags listed with Mark reviewed (applying a sheet version: D-280); /flights' suggestion list folded in; no `z` undo (nothing reversible in the API)
- D-240 Vehicles (item 23): CRUD; ownership history replaced whole by a checked SECURITY DEFINER function (no overlap, no gap, at commit and in the API); "Is it this one?" answers only yes/no per visible candidate, 20 plate guesses a day; merge moves every leg, keeps `merged_into`, audited; delete only while unused; rental quick-add; stats fold merged vehicles, unseen ones in one unnamed row; leg vehicle picker
- D-250 Detection polish + trip comparison (item 22): detection settings on `/review` (`GET`/`PUT /review/settings`, strict ranges, save queues detection); detections overlapping a hand-made confirmed trip without timed legs become candidates offered to it (`suggested_for`, Add / Shift+A); unused detection places deleted (`Place.made_by_detection`, trips 0011); `trips-v2`; bake-off trip comparison per source (`GET /history/bakeoff/trips`, misses and > 30 min boundary differences, read-only); no default changed
- D-270 Map matching (item 24): worker matches a drive/bus leg's points owner's history with the Kansas Valhalla (thin 25 m, ≤ 16,000 points / 150 km windows, overlap + stitch, Valhalla's split pieces joined, unmatched kept as GPS and flagged), new `map_matched` version (rule 5), attempts with reasons (trips 0012, owner-only); after confirm, "Match to roads" (`POST /legs/{id}/routes/match`, points owner only) and nightly backfill (04:57, ≤ 20/user); outside coverage nothing sent; 597 km in 5.3 s
- D-280 Apply a flagged trip sheet (item 43g): `/review`'s sheet flags open "Review the sheet's changes" (trip page links there); diff recomputed on every look, stale or replaced flags refused (409); pick trip fields, people, tags, rows (removals ticked one by one); importer's writer, routes untouched; link moves (same sheet = identical), trip stays "edited" (next changed sheet reviews again); audited; owner only
- D-290 Companion upload tokens (item 32b): per-device `upl_` token (hashed, shown once, revocable on /devices), accepted only on the five photo-upload endpoints for its own uploads; RLS gives token requests their own context with every other table closed (restrictive `upload_token_scope`); revoke stops in-flight uploads; `PhotoUpload.origin`; OIDC mapping (b), Timeline uploads and a trip list left for the companion's sign-in; bearer writes no longer hit the session CSRF check ([companion-upload.md](docs/companion-upload.md))
- D-300 Roles and contributions (item 33): one permissions block per trip (`access` = `policy.trip_access`, in list and detail) drives every trip control; the page explains what it leaves out; the bulk bar names trips a change can't take ("Leave them out"); note and photo consent by their author; Viewers are read-only on trips they own too (trips 0013)
- D-301 Model and effort per item: [X] Opus xhigh, [H] Opus high, [M] Sonnet high, [S] Sonnet medium, Haiku for trivial docs; one step up after rework, down after clean merges
- D-310 Android companion skeleton (item 44): `android/` with `:core` (pairing, Keystore-sealed token, resumable chunked uploader, queue; JVM tests vs a fake server) and `:app` (Compose pairing: scan, paste or link, always confirmed); Kotlin 2.4 / AGP 9.5, min 26, target 36; `./dev android build|test|release` in a pinned container capped at 2560 MiB; trip picker via a `trips_read` token scope (backend item), not the OIDC client; release key is Adam's ([docs/android.md](docs/android.md))
- D-320 Duplicate trips (item 34): duplicate check (overlap ≥ half the shorter trip, shared people or same owner) offered on the trip page and /review, dismissable; merge = one owner's two trips by whoever may edit both (earlier made stays), join = one's own trip into someone else's as contributions; SECURITY DEFINER moves in place, audited, narrower visibility, consent AND; preview with 409 when stale
- D-330 Request access, core (item 36): `/request-access` (Turnstile server-side, honeypot, 5 posts/h per address, 3/day per email, one thanks page after ≥ 0.5 s) off in production until Adam turns it on (refuses test keys, no SMTP); admin API + SPA `/app/admin` with Approve/Reject/allowlist/link behind a fresh sign-in (`prompt=login`, `auth_time` ≤ 5 min); `IdentityProvisioner` stub (dev) / manual (production); `notify` adapter (email; Web Push in 37); allowlisted addresses approved as the listing Admin; first-login welcome; accounts 0007
- D-340 Trip sheets: the "departs before arriving" / "arrives after leaving" checks apply only to a stop the tab visits once (round trips and revisits no longer warn falsely); leg-order checks still run everywhere
- D-350 Android companion uploads (item 45): share target for images (copied to a private outbox at once), the trip as a typed number until `trips_read`, a queue in one atomic file run by a user-initiated job (Android 14+) or expedited WorkManager work (8-13) with waits as delayed work, progress and one result notification per trip, an upload list with Retry/Remove, adaptive icon; a failed photo keeps its copy so Retry works; real-device check is Adam's ([docs/android.md](docs/android.md))
- D-360 Transfers (item 35): owners (Viewers too, for their frozen trips) offer trips and vehicles to an active Admin or Member, one or many as a batch; the recipient accepts (SECURITY DEFINER, audited; owner and purpose change, nothing recomputed) or declines, the offerer withdraws, offers expire after 30 days; vehicle handovers to accounts need an offer (replaces D-240's instant handover); /app/transfers, "Offer…" on trip and vehicle pages and the bulk bar, emailed recipient
- D-370 Web Push and invite links (item 37): `webpush` channel beside email (pywebpush; one VAPID key, `./dev vapid-keys`, email-only until one exists; generic payload with the path; endpoints only at known push services; 404/410 dropped); per-browser subscriptions under RLS with endpoint takeover (accounts 0008); "Turn on notifications on this device" (permission on click) and test push; service worker push/click handlers (`push-sw.js`); invite links/QR (`/admin/invites`, fresh sign-in, shown once, hashed, single use in SQL, address fixed) approved as the inviting Admin
- D-380 Flight exports (item 46a-1): MyFlightRadar24 and Flighty CSV map onto the template row shape and take the template importer's path (resolvers by date, report, grouping, rules 6 and 7); IATA/ICAO tried in turn, re-import key has no times, cancelled Flighty flights skipped and listed, diverted ones land at the diverted airport, codeshares warn; format picked or detected from the header on /app/imports ([flights.md](docs/design/flights.md) §12.3)
- D-390 Companion token scopes (item 44b): `UploadToken.scopes` set (`photos`, `trips_read`), new tokens get both, existing ones re-pair for the list; `GET /companion/trips` (id, title, dates of confirmed trips the account may add photos to, in progress then nearest, ≤ 50) through the token-only view `trips_companiontrip`; `GET /companion/session` (prefix, name, scopes, photo limits); Android pairing check uses it and the share screen picks trips from the list (typed number as fallback)
- D-400 Delta-review fixes 1 (item 42b): flight re-imports flag only the importer's own trips (others counted as "no longer yours"; the giver's stale links stay) with records and flags in one transaction; a future vehicle owner with another account needs an offer (vehicles 0004); the photo sweep skips a trip a merge holds; the dev copy prunes tokens, push subscriptions, open invites, allowlist and requests; invite form 16 KiB; push path normalised first.
- D-410 Delta-review fixes 2 (item 42c): automatic map matching only for GPS lines from the points owner's own history (a transferred trip's line is left; Match to roads explains); no `transfer` RLS context; Valhalla requests without proxies or redirects and a private `VALHALLA_URL` in production; `Cache-Control: private, no-store` on `/api/`; `deactivate_account` lists upload tokens and push subscriptions (`--revoke-devices`); purposes follow `can_view_trip`; upload tokens read no trip rows (photo limit via a definer function)
- D-420 Public sharing core (item 38): SQL snapshot builder owned by the owner role (travel_app has no access to `public_*`), rebuilt by triggers through the job system, withdrawn at once on sharing off/delete/transfer/failure; zones around every home of everyone on the trip (one server-wide radius, 1 km, migrate copies it); dates only, town-level stops, consent per person/note/photo + owner's photo pick; `/t/`, `/u/`, `/pm/` on `travel_public` (noindex, no cookies, no script, rate limits), only with `TRAVEL_PUBLIC_SHARING` and scope `all`; owner-only `PUT /trips/{id}/sharing`, preview; a transferred public trip becomes family with a new link
- D-430 Companion Timeline uploads (item 44c): opt-in `imports` upload-token scope (ticked on /devices when adding the device) opens the import uploads (`google_timeline`, `gpx`) and the token's own batches; runs exactly as a browser upload, origin recorded; RLS opens only its own sessions and batches (quota via a definer function); revocation aborts open uploads and fails imports not yet started; Android "Upload a Timeline export" (system file picker, same queue and uploader)
- D-440 Public sharing polish (item 39): profile bio + picture (own photo's stripped thumbnail, keyed address), interactive MapLibre map of the published lines (`/t/<slug>/map`, bundle from the app's origin, strict CSP, SVG fallback, existing basemap), stops' local times as an owner opt-in (leg times never), per-profile indexing opt-in (recorded; `/t/` links never indexed), line ends at zone edges trimmed 100–300 m by a keyed hash (stable per trip)
- D-450 Public sharing fixes (item 42d, second delta review): privacy zones moved off each home by a keyed amount (≤ radius/3, keyed by the home's cell) and widened to match; trims keyed by zone and crossing sector, so every page leaving home by one road is cut alike; a trip with a pinless home of anyone on it isn't published and can't be shared (counted in preview/status; Homes marks it); the sweep builds whenever any row is dirty (+ a retry after a skipped row); keyed photo ids; transfers reset times/description/picks/link; the owner always withdraws (`app.public_unshare`, Viewers too); stops of left-out legs left out; new link on re-share and listed→unlisted; description and link owner-only in SQL; go-live D pre-checks
- D-460 Backend type checking (item 46d): mypy + django-stubs pinned in dev requirements, `./dev typecheck` (also in `./dev lint`); baseline not strict, tests/migrations unchecked, small neutral fixes plus a documented per-module override list as the ratchet
- D-470 Desktop wrapper (item 46b): Tauri 2.12 in `desktop/` (core rules + app), server chosen on first run (https; http only on the LAN), the app's commands granted only to that origin and re-checked per call, no plugin commands or page scripts (tauri-plugin-dialog's `confirm` is always truthy), sign-in provider only via the server's own OIDC request, other links to the browser; native save dialog, opt-in watched folder (Import on click), native notifications (no Web Push), one fixed global shortcut (off); `./dev desktop build` makes a Linux .deb in a pinned container; Windows/macOS documented; no shell auto-updater (Q-22)
- D-480 Self-hosted regional PMTiles basemap (item 46c, T42): off until `TRAVEL_BASEMAP=on`; extracts of Protomaps builds via the pinned pmtiles container (`./dev basemap fetch`, size guard 1000 MB unless `--allow-large`); served by the app itself at `/basemap/` with range requests behind the login wall (no new CSP host), glyphs and sprites self-hosted; OpenFreeMap stays the default and the fallback outside the extract; public trip pages keep it unless `TRAVEL_BASEMAP_PUBLIC`; lower 48 and larger need Adam's storage OK ([basemap.md](docs/basemap.md))
- D-500 Person nicknames and the Admin's direct owner change (item 47, Adam's request): optional `person.nickname` (accounts 0012), shown "Nickname (Full Name)" and matched by pickers and the trip-sheet import (ambiguous → problem), never in public snapshots (sentinel-tested); the Admin changes the owner of confirmed trips they see to an active Admin or Member without an offer (trip page, bulk bar, `POST /transfers/reassign`, `manage reassign_trips` dry run by default), with an accepted offer's effects and a `trip_reassign` audit row (trips 0018); trip sheets take approximate dates, everyday stop kinds and a Needs review marker
- D-510 SPA assets pre-compressed (gzip + brotli) at image build and served by WhiteNoise by Accept-Encoding; hashed `/app/assets/*` immutable, `index.html`/`sw.js`/manifest keep `max-age=60` (item 43l).
- D-520 North America Valhalla built and served on Adam's desktop (`./dev valhalla desktop go`, 8 threads / 24 GB), LAN-only to production behind a Windows firewall allow+block pair; `north-america` coverage polygon; 3 s connect timeout + 60 s skip for fallback; `route_legs` routes unrouted drive/bus legs once, self-hosted only (item 48).

## 25. Open questions (for Adam, answer whenever — nothing is blocked on these)

| ID | Question | Current assumption |
|---|---|---|
| Q-1 | The GitHub repo `abcasada/travel-history` already exists and is **public**. Make it private? (`gh repo edit abcasada/travel-history --visibility private --accept-visibility-change-consequences`) | **Answered 2026-11-10:** leave public; keep contents public-safe. |
| Q-2 | When will the Ryzen 5 3600 / 32 GB migration happen? | **Answered 2026-11-10:** probably about 2 months out (around mid-January 2027). Develop on the current host with small data until then. |
| Q-3 | The SSD's volume group seems to have ~55 GB unallocated. Extend the root LV (`sudo lvextend -r -l +100%FREE ubuntu-vg/ubuntu-lv`)? It's a host change, so I won't do it. | **Done by Adam 2026-11-10:** root LV is 108 GB (about 70 GB free). Bulk data goes on the 1 TB HDD. |
| Q-4 | North America Valhalla build: rented cloud VM (first build, a few dollars) or local on the Ryzen host? | Locally on the Ryzen host: this Xeon lacks the RAM (11 GiB vs about 16–28 GB peak). Kansas extract until then. **Answered 2026-12-15:** built and served on Adam's Windows desktop, LAN-only to production (D-520, item 48); it can move to the Ryzen later without a rebuild. |
| Q-5 | Backup NAS: what OS/filesystem (ZFS, btrfs, Synology…)? Needed to make `docs/backup-nas.md` concrete. | Generic rsync-over-SSH pull + snapshots. |
| Q-6 | Should Viewers be able to contribute (notes/photos) to trips they're on, or stay read-only? | **Answered 2026-11-10:** read-only. |
| Q-7 | For participants without accounts (e.g. kids), who decides whether their name/legs appear on public pages? | **Answered 2026-11-10:** the managing user decides. |
| Q-8 | PWA install/service-worker testing needs HTTPS. Over plain LAN HTTP it won't install. Options: (a) SSH port-forward to `localhost`, (b) a dev hostname through the tunnel behind Cloudflare Access (that's exposure → your call), (c) a local CA. | **Answered 2026-11-10:** (a) SSH port-forward to localhost. |
| Q-9 | OpenRouteService's terms prohibit transmitting personal data. OK to send only user-drawn waypoints (outside NA / Valhalla down), or skip ORS and use only the FOSSGIS fallback there? | **Answered 2026-11-10:** user-drawn waypoints only, no identity. No ORS key yet; Valhalla only with the ORS fallback stubbed until a key is added. Item 25 built the ORS path (tested against mocks); it goes live when `ORS_API_KEY` is set. |
| Q-10 | Email: Resend (recommended) or SMTP2GO? Is Cloudflare Email Routing active on adamcasada.com (so I can double-check the SPF/DMARC records)? | **Answered 2026-11-17:** Resend. |
| Q-11 | Defaults OK? Privacy-zone radius 1 km; public pages show dates only; home addresses private by default. | **Still open (2026-11-10):** 1 km is the default for now, but Adam may revisit the radius soon; keep it a single setting that is easy to change. Dates-only and private home addresses assumed yes. Item 38 (D-420): the radius is `TRAVEL_PRIVACY_ZONE_RADIUS_M` in `.env`/`.env.prod` (at least 200 m); the next `migrate` (`./dev up`, `./dev prod deploy`) rebuilds every public page with it. Item 39 (D-440): times stay off by default; an owner may tick "Show times" per trip (stops' local times only). |
| Q-12 | Switch the secret scanner from gitleaks (now security-patches-only) to its successor Betterleaks? | **Answered 2026-11-17:** keep gitleaks; item 41 (the security review) tries Betterleaks. |
| Q-13 | Any intention to publish the source? (Would decide a license, e.g. MIT or AGPL.) | **Answered 2026-11-10:** MIT license (D-80). |
| Q-14 | Should family members be able to see each other's **vehicles' ownership history** (who owned it when), or only the vehicle and current owner? | **Answered 2026-11-10:** full history visible to family unless hidden. |
| Q-15 | The server's LAN address is DHCP-assigned. A DHCP reservation on the EdgeRouter would keep the dev binding stable (router change → yours). | **Resolved 2026-11-10:** the server already has a fixed address outside the router's DHCP range. |
| Q-16 | A participant contributed their own leg (e.g. a separate flight home) and is later removed from the trip. Should that leg keep sharing the trip with them, and who may delete it? | **Answered 2026-11-17:** the trip owner may delete a removed participant's leg. Built in item 13 (2026-11-19), for notes, tracks, tags and photos too (D-89). |
| Q-17 | GPSLogger's setup link (`gpslogger://properties/<https URL>`) downloads a settings file from a web address. Serving one would mean handing the token to anyone with that address (even short-lived, it passes through any proxy's logs). OK to skip it? | **Answered 2026-11-17:** yes, no hosted GPSLogger profile; copyable fields plus a token QR. |
| Q-18 | Trip spreadsheet layout (§28.2): the template puts the trip's fields (title, dates, purpose, people…) in a small block above the stops header. The block is optional, so row 1 can be the stops header, with the tab name as the title. OK? | **Answered 2026-11-18 (orchestrator, under Adam's delegation):** yes, an optional trip block above the stops header. |
| Q-19 | Trip spreadsheet re-import (§28.9): a stop or leg removed from the sheet is kept (rule 6). Should the preview offer an unticked, per-trip "also remove these N stops and legs" option, or should removal only ever happen in the app? | **Answered 2026-11-18 (orchestrator, under Adam's delegation):** yes, an unticked per-trip option in the preview; without it, missing rows are kept (rule 6). |
| Q-20 | Trip spreadsheet people (§28.3): a name in People that matches nobody in the app. Refuse the tab until the person is added in the app, or create the person during the import? | **Answered 2026-11-18 (orchestrator, under Adam's delegation):** neither silently: the preview lists unknown names with an unticked "create these people" option; left unticked, the tab is refused. |
| Q-21 | Trip spreadsheet: one trip per tab only, or also several small trips stacked in one tab (each with its own trip block)? | **Answered 2026-11-18 (orchestrator, under Adam's delegation):** one trip per tab for now. |
| Q-22 | Desktop app updates (D-470): the web app inside updates itself; the desktop shell has no auto-updater. Want one? It needs an update signing key (yours, kept offline like the Android release key) and a place to publish releases (a GitHub release or a static file on the server). Also: Windows or macOS builds wanted? | No auto-updater; install a newer `.deb` when there is one. Linux only until you say which other systems you use (docs/desktop.md "Windows and macOS"). |
