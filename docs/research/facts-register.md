# External facts register

Moved from PLAN.md §26 on 2026-11-10. Section numbers (§N.M) are kept so references
like "PLAN.md §N" still resolve; the section map in PLAN.md says which file holds each §.

## 26. External facts register

Every external fact this plan relies on, with source, date checked and confidence
(H = official docs/source/API, M = maintainer statement or inference, L = estimate). Full detail
and more sources: `docs/research/*.md`. Re-verify before acting on anything older than ~3 months.

| Topic | Fact | Source | Checked | Conf |
|---|---|---|---|---|
| AdventureLog | GPL-3.0 (GitHub NOASSERTION), v0.13.0 2026-08-12, 3.8k★, top author 45–56 % of 12-mo commits | `gh api repos/seanmorley15/AdventureLog` | 2026-10-19 | H |
| gpx.studio | MIT since 2024-06-28; anchor routing in `routing-controls.ts`/`simplify.ts` | github.com/gpxstudio/gpx.studio (LICENSE history, source) | 2026-10-19 | H |
| AirTrail | GPL-3.0; v3.13.0 2026-09-26; importers for MyFlightRadar24, Flighty, App in the Air, TripIt, JetLog, byAir | github.com/johanohly/AirTrail | 2026-10-19 | H |
| TREK | AGPL-3.0 since 2026-03-19 | github.com/liketrek/TREK | 2026-10-19 | H |
| Reitti | AGPL-3.0 from v5.0.0 (2026-07-05), MIT before | github.com/dedicatedcode/reitti/releases/tag/v5.0.0 | 2026-10-19 | H |
| Dawarich | AGPL-3.0 | github.com/Freika/dawarich | 2026-10-19 | H |
| GeoPulse | custom BSL 1.1 since v1.4.2 (2025-11-17), change date 2075-01-01 | github.com/tess1o/geopulse LICENSE | 2026-10-19 | H |
| maplibre-gl-directions | MIT, v0.10.1 2026-09-22, requires maplibre-gl ^6 | github.com/maplibre/maplibre-gl-directions | 2026-10-19 | H |
| GPL/AGPL/MIT | APK distribution triggers GPL §5c/§6; AGPL §13 network clause; MIT notice retention | gnu.org/licenses/gpl-3.0.html, /agpl-3.0.html; opensource.org/license/mit | 2026-10-19 | H |
| Valhalla | MIT; 3.9.1 2026-10-06; image `ghcr.io/valhalla/valhalla-scripted`; `server_threads` sets build concurrency | github.com/valhalla/valhalla (releases, docker/README.md) | 2026-10-19 | H |
| Valhalla | `format: osrm` output; trace defaults max_shape 16,000, max_distance 200 km | valhalla docs api/turn-by-turn, api/map-matching | 2026-10-19 | H |
| Valhalla NA build | peak RAM ≈ 16–28 GB @4 threads, 120–150 GB disk, 2–6 h on NVMe | scaled from issues #5698, #5910, #6201, #6312, #6341, #4140 | 2026-10-19 | L |
| Valhalla on this CPU | no AVX flags in build | Dockerfile, CMakeLists | 2026-10-19 | M |
| Valhalla on this CPU (tested) | `valhalla-scripted:3.9.1` (digest sha256:6238809f…dfd956, built 2026-10-06) builds Kansas tiles, routes and map-matches on the Xeon W3565 (no AVX) | `./dev valhalla build` + `./dev valhalla smoke` on this host | 2026-11-18 | H |
| Valhalla releases | 3.9.2 2026-11-14, 3.9.3 2026-11-17 (too new for D-78's 14 days; 3.9.1 kept) | GitHub releases API; ghcr.io tags | 2026-11-18 | H |
| Valhalla Kansas build (measured) | 188 s total with 2 threads (download 43, time zones 14, admins 5, tiles 124, tar 1); peak 773 MiB anon (1,977 MiB cgroup incl. page cache); build dir 422 MB (tar + admins + tz), loose tiles 298 MB deleted; service 130–237 MiB | BUILD_INFO.json, docker stats, cgroup memory.peak | 2026-11-18 | H |
| Geofabrik | north-america 19.51 GB; kansas 117 MB | download.geofabrik.de (Content-Length) | 2026-10-19 | H |
| Geofabrik | kansas-latest.osm.pbf 117,988,533 B, Last-Modified 2026-11-17; `.md5` published next to each extract | HTTP HEAD; download.geofabrik.de | 2026-11-18 | H |
| OpenRouteService | free: directions 2,000/day, 40/min; ≤ 50 waypoints; results CC-BY-SA 4.0; attribution required; prohibits transmitting personal data | account.heigit.org (plans bundle, /info/tos), openrouteservice.org/restrictions | 2026-10-19 | H |
| FOSSGIS OSRM | ≤ 1 req/s, valid User-Agent, no heavy use, attribution | routing.openstreetmap.de/about.html | 2026-10-19 | H |
| Google Maps Platform | ToS §3.2.3(e) no non-Google maps; SST §4.2/4.3, §17, §19: no non-Google map, lat/lng cache ≤ 30 days; §A.3 place IDs cacheable | cloud.google.com/maps-platform/terms (2026-08-26), …/maps-service-terms (2026-10-15) | 2026-10-19 | H |
| OpenFreeMap | free, no key, no request limits, commercial OK, attribution OpenMapTiles + OSM; bulk download ≤ 3,000 tiles/50 MB | openfreemap.org/tos (2026-10-14) | 2026-10-19 | H |
| PMTiles | go-pmtiles v1.31.2; `pmtiles extract --bbox/--region` | docs.protomaps.com | 2026-10-19 | H |
| Martin | v1.16.1; no built-in authentication | maplibre/martin docs (run-with-nginx) | 2026-10-19 | H |
| MapLibre | maplibre-gl 6.15.0 (BSD-3); react-map-gl 8.1.3 supports v6 | GitHub releases | 2026-10-19 | H |
| Antimeridian | MapLibre draws across 180° with unwrapped longitudes; turf greatCircle splits | maplibre example; turf README | 2026-10-19 | H |
| PostGIS image | `postgis/postgis:18-3.6`, amd64, PG18 volume at `/var/lib/postgresql` | Docker Hub, docker-postgis README | 2026-10-19 | H |
| Django | 6.1.2 (2026-10-06); 6.1 supported to Dec 2027; 6.2 LTS Apr 2027; Python 3.12–3.14; built-in CSP | djangoproject.com/download, release notes | 2026-10-19 | H |
| Procrastinate | 3.10.0; Django integration; queueing_lock; periodic tasks | procrastinate.readthedocs.io | 2026-10-19 | H |
| Django Ninja / DRF | Ninja 1.7.1 (Django 6.1 OK); DRF "feature-complete" | GitHub; django-rest-framework.org/community/contributing | 2026-10-19 | H |
| PostgreSQL RLS | owners bypass unless FORCE; BYPASSRLS bypasses; set_config local; views use owner privileges | postgresql.org/docs/current (ddl-rowsecurity, functions-admin, sql-createview) | 2026-10-19 | H |
| CPU compatibility | numpy ≥ 2.4 needs x86-64-v2; all chosen wheels/tools ran on this Xeon (no AVX) | numpy 2.4.0 notes; smoke tests on host | 2026-10-19 | H |
| Authentik | 2026.8.4 (2026-10-14); no Redis since 2025.10; ~2–2.5 GB RAM; app access via group bindings (none = everyone); invitations API; Authenticator Validation `configure`; WebAuthn/TOTP; SMTP env vars | docs.goauthentik.io, release notes, schema.yml 2026.8.4, issues #20537/#25683 | 2026-10-19 | H/M |
| Authentik ID token | `amr` built from the login event: `password` → `pwd`, passwordless WebAuthn → `user`, a certificate → `sc`, any MFA device → `mfa`; omitted when empty. `auth_time` always set; `iss` per provider (`…/application/o/<slug>/`) | github.com/goauthentik/authentik `providers/oauth2/id_token.py`, `common/oauth/constants.py` (main) | 2026-11-23 | H (main; re-check against the deployed version) |
| Authentik end-session | `post_logout_redirect_uri` honoured only if listed in the provider's post-logout redirect URIs (strict or regex) and sent with a valid `id_token_hint` (signature, audience, issuer; expiry not checked); otherwise no redirect | github.com/goauthentik/authentik `providers/oauth2/views/end_session.py` (main) | 2026-11-23 | H (main) |
| Authentik sessions and tokens (item 42a) | The User Login stage's Session duration defaults to `seconds=0` (Authentik's session ends with the browser); every authorization request re-evaluates the application's policy bindings; access tokens are JWTs whose claims follow the scope mappings (expected to include the profile scope's `groups`; phase 9 to confirm) | docs.goauthentik.io (User Login stage, applications, OAuth2 provider); not verified against the deployed version | 2026-11-24 | M |
| Base images (item 42a) | python:3.13.16-slim-trixie `cf50a4f6…` (pushed 2026-10-21), node:24.22.0-trixie-slim `a6155384…` (2026-10-21), postgis/postgis:18-3.6 `4a43e3c3…` (2026-10-26, PostgreSQL 18.6, PostGIS 3.6.4); all still ship openssl 3.5.7, Debian's security archive has 3.5.9 | Docker Hub tag API, `docker buildx imagetools inspect`, `dpkg -l` in the images | 2026-11-24 | H |
| Secure cookies on localhost | Chrome 89+ and Firefox 75+ accept `Secure` cookies set over `http://localhost`; Safari doesn't | Mozilla bug 1618113 (Firefox 75); MDN Set-Cookie as quoted by secondary sources (Chrome 89, Safari); not tested in a browser here | 2026-11-23 | M |
| OIDC libs | Authlib 1.9.1; mozilla-django-oidc 5.0.2 declares ≤ Django 5.2; allauth 65.20 | PyPI, project docs | 2026-10-19 | H |
| mock-oauth2-server | 6.1.2 (2026-10-18), PKCE, interactive login, claim mapping per subject | github.com/navikt/mock-oauth2-server | 2026-10-19 | H |
| Resend | free 3,000/month, 100/day, 3 domains, 30-day logs; SMTP smtp.resend.com:587 user `resend`; DNS MX/TXT on `send.`, DKIM `resend._domainkey` | resend.com/docs (quotas, send-with-smtp, knowledge-base/cloudflare) | 2026-10-19 | H |
| SMTP2GO | free 1,000/month, 200/day; CNAME-based DKIM/return-path | smtp2go.com/pricing, support articles | 2026-10-19 | H/M |
| SPF/DMARC | one SPF record per name (RFC 7208 §3.2), ≤ 10 lookups; DMARCbis RFC 9989 drops `pct` | rfc-editor.org/rfc/rfc7208; redsift.com | 2026-10-19 | H/M |
| Turnstile | free 20 widgets; siteverify endpoint; test keys `1x00000000000000000000AA` / secret `1x0000000000000000000000000000000AA` | developers.cloudflare.com/turnstile | 2026-10-19 | H |
| Web Push / ntfy | iOS 16.4+ home-screen only, no action buttons on Safari; ntfy v2.32.0, iOS needs upstream relay | MDN browser-compat-data; docs.ntfy.sh | 2026-10-19 | H |
| Cloudflare | 100 MB request body on Free; 125 s proxy timeout; multiple hostnames per tunnel | developers.cloudflare.com (413, 524, tunnel routing) | 2026-10-19 | H |
| Cloudflare headers | `X-Forwarded-Proto` is the visitor's scheme and a client-sent value is overwritten; `CF-Connecting-IP` is the visitor's address (recommended over X-Forwarded-For) | developers.cloudflare.com/fundamentals/reference/http-headers | 2026-11-17 | H (CF-Connecting-IP overwrite: M, inferred from the doc and the other apps on this host) |
| cloudflared origin settings | `disableChunkedEncoding` (UI "Disable Chunked Encoding", default false): cloudflared otherwise sends bodies chunked; "useful if you are running a WSGI server". `httpHostHeader` default empty (original Host kept). Ingress `path` is a Go regex; the catch-all `http_status:404` answers unmatched requests; the dashboard creates the route's proxied CNAME to `<UUID>.cfargotunnel.com` | developers.cloudflare.com/tunnel/advanced/origin-parameters; …/local-management/configuration-file; ~/infra/TUNNELS.md | 2026-11-17 | H (auto-created CNAME: M, from TUNNELS.md) |
| Docker ≥ 28 networking | Direct routing from other hosts to ports published on 127.0.0.1 is blocked unless `allow-direct-routing` is set (this host: 29.8.2, not set) | docs.docker.com/engine/release-notes/28; docker.com blog "Hardening Container Networking by Default"; /etc/docker/daemon.json | 2026-11-17 | H |
| Timeline export (Android) | `semanticSegments`/`rawSignals`/`userLocationProfile`; `"lat°, lng°"`; placeId only, no names | mlocati/gmaps-timeline-json schema; dawarich.app blog; bobg/lohi | 2026-10-19 | H |
| Timeline export (iOS) | bare array, `geo:lat,lng`, string numbers, `placeID`, minute-offset path points | dawarich #2587; RouteConverter #351 | 2026-10-19 | M-H (unverified here) |
| OwnTracks | HTTP POST JSON, Basic auth, `[]` response, `owntracks:///config?inline=` remote config | owntracks.org/booklet | 2026-10-19 | H |
| Overland | batch GeoJSON, Bearer token, `{"result":"ok"}`, `overland://setup?url=&token=&device_id=` | github.com/aaronpk/Overland-iOS README | 2026-10-19 | H |
| GPSLogger | custom URL with placeholders, no native OwnTracks format, v137 | mendhak/gpslogger FAQ | 2026-10-19 | H |
| Colota | AGPL-3.0 Android tracker v1.20.0; OwnTracks/Overland templates; `colota://setup?config=` QR | github.com/dietrichmax/colota docs | 2026-10-19 | H |
| OwnTracks fields | `location` fields: lat, lon, tst required; acc, alt, vac, vel (km/h), cog, rad, batt, bs (0–3), p, m, t, conn, tid, topic, SSID, BSSID, poi, tag, image, imagename, inregions, inrids, created_at, motionactivities; Android also `_id`, `source` (and possibly `modeId`, `qos`, `retained`) | owntracks.org/booklet/tech/json; owntracks/android MessageLocation.kt, MessageBase.kt | 2026-11-16 | H (Android extras M) |
| Overland fields | location properties: timestamp, altitude, speed, course, horizontal/vertical_accuracy, speed/course_accuracy (-1 unknown), motion, battery_state, battery_level (0–1), wifi, wifi_bssid, device_id, unique_id, trip_id, trip_mode, tracking stats (pauses, activity, desired_accuracy, deferred, significant_change, locations_in_payload); top level `locations`, `current`, `trip`; trip records as Features with `properties.type = "trip"` | overland.p3k.app/api | 2026-11-16 | H |
| Colota setup link | `colota://setup?config=<standard base64 JSON>`; keys include endpoint, apiTemplate (`owntracks`, `overland`, …), httpMethod, auth.{type none/basic/bearer, username, password, bearerToken}, interval, distance, syncInterval, overlandBatchSize (1–500); confirmation screen masks secrets; OwnTracks template sends `_type, tid, lat, lon, acc, alt, vel, batt, bs, tst, cog` | colota.app/docs/guides/deep-link-setup; colota.app/docs/integrations/owntracks | 2026-11-16 | H |
| Battery | dontkillmyapp.com vendor steps; Android 14 location FGS rules | dontkillmyapp.com; developer.android.com | 2026-10-19 | H |
| OurAirports | public domain (Unlicense), daily; closed airports have empty iata_code, old codes in keywords | github.com/davidmegginson/ourairports-data | 2026-10-19 | H |
| OpenFlights | ODbL + DbCL; airlines 2017, stale; Active unreliable | openflights.org/data.php | 2026-10-19 | H |
| Flight dataset pins | OurAirports airports.csv commit 845fd12 (2026-11-17) sha256 3d7eeb55…; OpenFlights airlines.dat 5d623a6 (2017-02-02) 39be1a43…; planes.dat 4847887 (2019-05-07) 04ba4193… | GitHub API commits?path= | 2026-11-18 | H |
| Airport code changes (bundled overrides) | DEN Stapleton → DIA 1995-02-28; HKG Kai Tak → Chek Lap Kok 1998-07-06; MUC Riem → new MUC 1992-05-17; Tegel last flight 2020-11-08; BER opened 2020-10-31; Fornebu → Gardermoen 1998-10-08 | general knowledge, matches OurAirports keywords | 2026-11-18 | M (exact boundary day) |
| Airline code reuse (bundled overrides) | Pan Am (PA) ceased 1991-12-04; TWA (TW) last flight 2001-12-01; T'way uses TW from 2010 | general knowledge | 2026-11-18 | M |
| Natural Earth | public domain; v5.1.x; use `ISO_A2_EH` | naturalearthdata.com | 2026-10-19 | H |
| Census | 2025 cartographic boundary counties `cb_2025_us_county_500k.zip` | www2.census.gov/geo/tiger/GENZ2025/shp/ | 2026-10-20 | H |
| Natural Earth release (item 14a-1) | Latest tag v5.1.2 = commit f1890d9f (2022-05-13); no newer release. `geojson/ne_10m_admin_0_countries.geojson` 13,287,234 B sha256 239eec57…, 258 features; `ne_10m_admin_1_states_provinces.geojson` 40,726,851 B 22d0e3ad…, 4,596 features. Licence: public domain (terms of use: "No permission is needed", credit appreciated). Admin-0 fields upper case (NE_ID, ISO_A2_EH, ADM0_A3), admin-1 lower case (ne_id, iso_3166_2, iso_a2, adm1_code, gn_id); "-99" means no value | api.github.com/repos/nvkelso/natural-earth-vector/tags; raw.githubusercontent.com; naturalearthdata.com/about/terms-of-use | 2026-11-24 | H |
| Census county pin (item 14a-1) | `cb_2025_us_county_500k.zip` 11,758,981 B, Last-Modified 2026-04-23, sha256 aa976c00…; shapefile in NAD83 (EPSG:4269) with UTF-8 `.cpg`; fields GEOID, NAME, NAMELSAD, STATEFP, STUSPS. Licence: public domain (US federal government work, 17 U.S.C. §105) | HEAD + download of www2.census.gov/geo/tiger/GENZ2025/shp/; census.gov open data policy | 2026-11-24 | H |
| GeoNames | CC BY 4.0; cities500 13 MB; admin1 codes often FIPS | download.geonames.org/export/dump/readme.txt | 2026-10-20 | H |
| GeoNames dump pins (item 14) | Files regenerated daily at unversioned URLs (Last-Modified ≈ 03:00 UTC). Snapshot 2026-11-18: cities500.zip 13,934,578 B sha256 682a5f7e…; US.zip 71,109,884 B 3434a3a5…; countryInfo.txt 79f8f59e…; admin1CodesASCII.txt 2e4867f5…. 237,315 cities500 rows; US.zip has 168,827 kept populated places. asciiname transliterates (Zürich → "Zuerich"); New York's name is "New York City" | HEAD + download of download.geonames.org/export/dump/ | 2026-11-18 | H |
| ijson | 3.6.0 with C backend wheels | pypi.org/project/ijson | 2026-10-19 | H |
| defusedxml | 0.7.1 (stable release installed in the image; PSF licence); openpyxl 3.1.5 switches its XML parsing to it when importable (`openpyxl.xml.DEFUSEDXML`, checked in a test) | pypi.org/project/defusedxml; openpyxl source | 2026-11-24 | M |
| Immich | v3.3.3; scoped API keys; `POST /api/search/metadata` with `filter.takenAt` (v3.2+); thumbnails `size=thumbnail|preview`; `PUT /api/assets/{id}` lat/long; no OAuth for third parties | immich OpenAPI spec v3.3.3; docs.immich.app | 2026-10-19 | H |
| Tauri | 2.13.1 latest stable (2026-12-12); 3.0 in alpha. Used (D-470): tauri 2.12.7, tauri-build 2.7.6, CLI 2.12.6 (2026-11-18), global-shortcut 2.4.1, opener 2.7.3, rfd 0.17.2, notify-rust 4.19.0 | crates.io API | 2026-12-14 | H |
| Tauri IPC from remote pages | A remote origin reaches no command unless a capability lists it in `remote.urls`; with an app manifest every app command needs a permission (`allow-<command>`); capabilities can be added at run time (`Manager::add_capability`, feature `dynamic-acl`, on by default) | tauri 2.12.7 source: `src/webview/mod.rs` `on_message`, `src/ipc/capability_builder.rs`; tauri-build 2.7.6 `src/acl.rs` | 2026-12-14 | H |
| Tauri plugin page scripts | tauri-plugin-dialog 2.8.4 injects a script into every page replacing `alert`/`confirm` with async plugin calls (`confirm` returns a Promise); tauri-plugin-notification 2.8.1 replaces `window.Notification`; opener 2.7.3's click script is off with `open_js_links_on_click(false)` | the crates' `src/init-iife.js` and `lib.rs` | 2026-12-14 | H |
| Tauri raw IPC under a strict CSP | Tauri's JS first tries `fetch` to the `ipc:` custom protocol; a page CSP without it (`connect-src 'self'`) blocks that and it falls back to `postMessage`, where a raw byte response is delivered by `eval` as a JSON array | tauri 2.12.7 `scripts/ipc-protocol.js`, `src/ipc/protocol.rs` | 2026-12-14 | H |
| WebKitGTK + MapLibre | The app's MapLibre map renders in Tauri's WebKitGTK 4.1 webview (Debian 12, software GL under Xvfb) | item 46b's smoke run | 2026-12-14 | M (not yet on real desktop GPU) |
| Android | AppAuth-Android 0.11.1 (2021, still used); WorkManager 2.12.0; Android 15 dataSync 6 h/24 h; UIDT jobs API 34+; Play target API 36 | GitHub/Maven; developer.android.com | 2026-10-19 | H |
| Node | Node 24 LTS (EOL 2028-04-30); Node 26 LTS 2026-10-28 | nodejs/Release schedule.json | 2026-10-19 | H |
