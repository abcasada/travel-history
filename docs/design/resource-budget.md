# Resource budget

Moved from PLAN.md §21 on 2026-11-10. Section numbers (§N.M) are kept so references
like "PLAN.md §N" still resolve; the section map in PLAN.md says which file holds each §.

## 21. Resource budget

Target host: Ryzen 5 3600 (6C/12T), 32 GB RAM, SSD + HDD. Measured numbers replace these
after the first real import.

| Component | CPU | RAM | Disk | Notes |
|---|---|---|---|---|
| Travel app: `web` | 1 core steady | 768 MB cap | — | gunicorn 2 workers × 4 threads |
| Travel app: `ingest` (tracker endpoint before go-live, D-85; production stack since D-96) | idle except tracker posts | 512 MB cap (~190 MB measured 2026-11-17) | — | same image as `web`, 2 workers × 4 threads; retired or kept tracker-only at go-live |
| Travel app: `worker` | 1 core steady, bursts to 3–4 during imports | 1.5 GB cap | — | streaming imports keep memory flat |
| Travel app: `db` (PostGIS) | shared | 1.5 GB cap (`shared_buffers` 512 MB) | ~60 GB SSD at maturity | points table dominates (~100 B/row + indexes; 20 M points ≈ 5 GB) |
| Travel app total | 2 steady, 4 burst | **≤ 4 GB** | 60 GB SSD | |
| Raw import archive | — | — | ~50 GB HDD | zstd ≈ 10–15 % of JSON size |
| Basic photos | — | — | ~10 GB HDD to start | 2048 px display + 400 px thumbs |
| Backup outbox | — | — | ≈ size of DB dump + raw + photos (encrypted) on HDD | |
| Valhalla NA (shared) | 1–2 cores | ~2 GB steady (page cache) | ~100 GB SSD budget; 20–35 GB steady after build, 120–150 GB during a build | build peak RAM ≈ 16–28 GB (§13.5) |
| Valhalla NA on Adam's desktop (item 48, D-520; not this server) | build: 8 threads on 24 cores; serving: 4 threads, idle between requests | build: 24 GB container limit in a 26 GB WSL2 VM (+ 32 GB swap as insurance), estimate ≈ 20 GB peak; serving: 4 GB limit (tile cache 256 MB/thread, the tar memory-mapped) | ≈ 150 GB during the build, ≈ 25–40 GB after (extract kept for rebuilds) on the desktop's NVMe; nothing on the server | measured figures land in that build's `BUILD_INFO.json`; server cost: none beyond LAN requests ([guide](../valhalla-desktop.md)) |
| Authentik (separate project) | 1 core | ~2–2.5 GB (server 0.5–0.8 GB, worker 0.5–1 GB, PostgreSQL; no Redis since 2025.10) | ~2 GB | |
| Immich | separate project, not counted | | | ML container needs x86-64-v2 |

**Current host (Xeon W3565, 11 GiB, 28 GB free SSD):** fine for development with synthetic data,
a Kansas Valhalla extract and a few years of real history (≈ 3–4 GB RAM for the stack). It
cannot hold the North America build, and the 60 GB SSD budget does not fit until the migration
(or until the ~55 GB unallocated in the volume group is added to the root LV — a host change, Q-3).

### 21.1 Measured: 1 GB synthetic Timeline import (2026-11-17, work-order item 3, audit #4)

Repeatable with `./dev import-scale-test [size_mb]` (scripts/import-scale-test.sh +
backend/tests/scale/import_scale.py; not part of any pytest suite). It streams a synthetic Android
on-device export (jittered public city centres, ~10 years, a road trip a month; raw positions every
60 s from 06:00 to 22:00, wifiScan + activityRecord every 5 min), uploads it over HTTP through the
chunked upload API as a throwaway user, lets the dev worker archive and import it, measures, and
deletes everything again. It fails if the import fails, counts differ, or the worker's peak RSS
reaches its limit. Host: Xeon W3565, dev stack (runserver, worker under watchfiles), bulk on the
SSD (D-84).

| Measure | Result |
|---|---|
| File | 1,081 MB JSON: 37,571 segments (17,067 visits, 10,193 activities, 10,193 paths, 118 memories), 209,962 path points, 3,412,800 raw positions, 1,365,120 other signals; 3,555 days |
| Generate | 100 s |
| Upload (33 × 32 MB chunks over HTTP) | 37 s |
| Archive (SHA-256, zstd, verify) | 35 s; raw file 96 MB (8.8 % of the JSON) |
| Import (parse, diff, insert) | 972 s (16.2 min), ≈ 3,700 points/s |
| Worker peak RSS (VmHWM) | **272 MiB of the 1,536 MiB limit (18 %)**; sampled anon peak 230 MiB; cgroup memory.peak 818 MiB including reclaimable page cache. A 20 MB run peaked at 209 MiB, so memory stays flat with size. |
| Counts | all match: 3,412,800 google_raw + 209,962 google_path points; segments by kind identical |
| DB growth | 1,241 MB total. `history_locationpoint` +1,198 MB (heap 540, indexes 659) for 3.62 M points ≈ 347 B/point all-in; `history_timelinesegment` +43 MB (heap 30, indexes 11) |
| Cleanup | rows deleted, VACUUM FULL; DB back to 22 MB, var/bulk back to 24 KB |

Budget check: **pass**. Memory is far under the cap; no time budget is set, and 16 min per GB is
acceptable for a one-off import. The DB row above underestimates points: at ~350 B/point,
20 M points ≈ 7 GB (not 5 GB), still inside the 60 GB SSD budget.

History tiles against this volume (one user, 3.62 M points, ANALYZEd; tile over the dense home
area; ms for 3 requests, first then warm; runserver adds ~65 ms, measured on empty tiles):

| Tile | z0 | z3 | z6 | z10 | z16 |
|---|---|---|---|---|---|
| points, all history | 2145 / 923 / 926 | 1564 / 1479 / 1547 | 1786 / 1769 / 1785 | 1352 / 1296 / 1322 | 4839 / 1668 / 2001 (aggregated: > 10,000 points) |
| points, one year (`from`/`to`) | 416 / 359 / 347 | 400 / 425 / 403 | 460 / 442 / 428 | 379 / 400 / 416 | 616 / 633 / 1120 |
| segments, all history | — | — | 683 / 161 / 170 (truncated at 3,000) | 176 / 167 / 173 (truncated) | 162 / 153 / 151 (truncated) |
| segments, one year | — | — | 141 / 138 / 140 (truncated) | 149 / 145 / 141 (truncated) | 134 / 128 / 136 |

Coverage strip for one year: 1,037 ms (365 days). All tiles stayed under the 10 s statement
timeout, but whole-history point tiles take 1–2 s each (≈ 5 s cold at z16), so a map view of
~12 tiles is slow. This is the input for item 5a's per-day grid roll-up. Segment tiles are fine
at this volume but are always truncated over the home area.

**After work-order item 5a (2026-11-17, same test and data, D-86).** Point tiles and the
coverage strip read the trigger-maintained roll-up (`history_pointrollup`, history migrations
0010 and 0013); segments are found by `seg_key` (0011) and dense segment tiles are merged instead
of truncated. ms over HTTP through runserver (~55–65 ms of that is runserver), first then warm:

| Tile | z0 | z3 | z6 | z10 | z13 | z16 | z18 |
|---|---|---|---|---|---|---|---|
| points, all history: before | 2145 / 923 / 926 | 1564 / 1479 / 1547 | 1786 / 1769 / 1785 | 1352 / 1296 / 1322 | — | 4839 / 1668 / 2001 | — |
| points, all history: after | 199 / 50 / 50 | 894 / 62 / 63 | 783 / 94 / 83 | 757 / 128 / 129 | 755 / 274 / 265 | **76** / 73 / 84 | 57 / 56 / 61 |
| points, one year: before | 416 / 359 / 347 | 400 / 425 / 403 | 460 / 442 / 428 | 379 / 400 / 416 | — | 616 / 633 / 1120 | — |
| points, one year: after | 415 / 57 / 55 | 134 / 94 / 71 | 67 / 84 / 79 | 83 / 91 / 93 | 132 / 132 / 171 | 76 / 80 / 61 | 56 / 77 / 56 |
| segments, all history: before | — | — | 683 / 161 / 170 (cut at 3,000) | 176 / 167 / 173 (cut) | — | 162 / 153 / 151 (cut) | — |
| segments, all history: after | — | — | 1058 / 318 / 342 (merged, 1 KiB) | 426 / 421 / 408 (merged, 93 KiB) | 577 / 518 / 471 (merged; cut at 10,000 features) | 329 / 344 / 330 (merged, 216 KiB) | — |
| segments, one year: after | — | — | 146 / 149 / 129 (merged) | 146 / 163 / 167 (merged) | 195 / 186 / 185 | 169 / 151 / 164 | — |

- Targets: whole-history point tiles under 300 ms warm at every zoom (worst z13, 265–274 ms,
  273 KiB: about 18,000 cells of 37 m over the dense home area) — **met**; z16 under 1 s cold
  (76 ms) — **met**. The first request at each zoom after the import is 0.2–0.9 s while the
  roll-up's pages are read from disk.
- Coverage strip, one year: before 1,037 ms; after 411 ms on that first, cold request over HTTP
  (the run timed it once) and 85 ms warm in-process (~145 ms over HTTP), from the hourly
  roll-up rows. The script now times it three times.
- Segment tiles no longer drop segments: dense tiles merge coinciding (simplified, 4-px-snapped)
  lines with a count `n`. They take 0.3–0.5 s over the dense home area for the whole history
  (they used to stop at the newest 3,000). Only the whole-history z13 tile still exceeds 10,000
  merged features in this synthetic data (each path vertex is jittered ±22 m, so tracks rarely
  coincide at 76 m spacing); it keeps the most travelled.
- Cost: the import took 1,330 s instead of 972 s (+37 %, the triggers' upserts; worker memory
  unchanged, peak RSS 271 MiB). The roll-up holds 2.33 M rows (1.79 M day, 0.47 M year, 68 k
  hour) in 429 MB (heap 191, indexes 238), 36 % on top of the points' 1,197 MB: about 465 B per
  point all-in, so 20 M points ≈ 9.3 GB, still inside the 60 GB SSD budget. If space gets tight,
  the cheapest cut is the surrogate `id` column and its index (a composite primary key), or
  coarser time buckets than days at zoom 18–20. Cleanup through the delete trigger left no rows.

### 21.2 Measured: Valhalla Kansas build and service (2026-11-18, work-order item 17)

`./dev valhalla build` with the Geofabrik Kansas extract (113 MiB, Last-Modified 2026-11-17),
image `valhalla-scripted:3.9.1` (pinned by digest), 2 build threads, elevation and transit off,
admins and time zones on, on the Xeon W3565 with the data on the SSD (`valhalla/data/`).
Numbers from the build's `BUILD_INFO.json`, cgroup `memory.peak` and `docker stats`.

| Measure | Result | routing.md §13.5 estimate |
|---|---|---|
| Build time | **188 s**: download 43, time zones 14 (fetches the shapefile), admins 5, tiles 124, tar 1 | tens of minutes |
| Build peak RAM | **773 MiB** anonymous; 1,977 MiB cgroup peak including page cache (4 GiB limit) | < 2 GB |
| Disk | build directory 422 MB (tiles.tar + admins + time zones); loose tiles (298 MB) deleted after tarring; extract 113 MB; `valhalla/data/` 534 MB total. During a rebuild the new build sits beside the old one (≈ +0.7 GB peak) | ~1–2 GB |
| Service RAM | 130 MiB idle after the smoke test; **237 MiB peak** after a 15,880-point map-match (1 GiB limit) | a few hundred MB |
| Latency | route Wichita → Salina (144.7 km): 410 ms first request; map-match of 2,891 points: 312 ms; 15,880 points: 0.8 s | — |

All well inside the estimates. The NA figures in §13.5 remain unmeasured estimates; the first NA
build runs on Adam's desktop (item 48, D-520), and its `BUILD_INFO.json` (seconds per stage, peak
anonymous and cgroup memory, sizes) is the measurement to copy here when it lands.

### 21.3 Measured: GeoNames gazetteer (2026-11-18, work-order item 14)

`./dev manage load_gazetteer`, pinned snapshot of 2026-11-18, on the Xeon W3565 with the dev
stack running.

| What | Measured |
|---|---|
| Downloads cached in `/bulk/reference` | 85 MB: `cities500.zip` 13.9 MB, `US.zip` 71.1 MB (307 MB unzipped, read straight from the zip), `countryInfo.txt` 32 kB, `admin1CodesASCII.txt` 152 kB |
| Rows | 385,097 places: 237,315 from cities500 + 147,782 more from the 168,827 US populated places kept (PPL, PPLA–PPLA5, PPLC, PPLL, PPLS, PPLF, STLMT; neighbourhoods and abandoned or historical places skipped); 252 countries, 3,865 admin-1 names |
| DB | `geo_geonamesplace` 202 MB (heap 117 MB, indexes 85 MB incl. two prefix indexes ≈ 19 MB each); names tables 1 MB. Dev DB 301 MB → 504 MB |
| Load time | about 3 min 15 s for all four files (re-runs upsert, same time) |
| Search | 2–55 ms on the dev DB (a 2-letter prefix like "sa" is the slow end) |

Worth it: the US small-town file costs ~70 MB of download and ~80 MB of DB for every small Kansas
town GeoNames knows. Well inside the SSD budget.

### 21.4 Measured: production and development stacks side by side (2026-11-19, work-order item 40a)

The production stack (`travel-history-prod`, D-96) runs beside the development stack on the
Xeon W3565 (11 GiB RAM, 4 GiB swap), with Authentik and the Kansas Valhalla running too and the
other apps as usual. Production was freshly deployed and empty (item 40b copies the data in);
development held Adam's real data (batch 33, 385,097 gazetteer places). `free -m` and
`docker stats` (anonymous memory; page cache excluded), sampled idle:

| What | Before production | With production |
|---|---|---|
| Host `available` | 5,777 MiB | **5,210 MiB** |
| Host `used` / swap used | 5,650 MiB / 521 MiB | 6,217 MiB / 521 MiB |
| All containers | — | 3,995 MiB |

| Container | Measured | Cap (`mem_limit`) |
|---|---|---|
| prod `db` (empty) | 75 MiB | 1,536 MiB (`shared_buffers` 512 MB, as dev) |
| prod `web` (gunicorn 2 × 4, read-only root) | 198 MiB | 768 MiB |
| prod `worker` | 91 MiB | 1,536 MiB |
| prod `backup` | 1 MiB | 512 MiB |
| prod `ingest` (stopped; ~190 MiB when running, §21) | — | 512 MiB |
| prod `tools` (one-off `./dev prod manage`) | — | 1,536 MiB |
| dev `db` (real data) | 589 MiB | 1,536 MiB |
| dev `web` (runserver) / `worker` | 168 / 107 MiB | 768 / 1,536 MiB |
| dev `frontend` (Vite) / `oidc` / `mail` | 478 / 130 / 11 MiB | 1,280 / 512 / 128 MiB |
| Authentik server / worker / PostgreSQL | 666 / 282 / 148 MiB | none |
| Valhalla (Kansas) | 236 MiB | 1,024 MiB |

- **Production costs about 370 MiB idle while empty.** With the real data (item 40b: about
  0.6 GB of tables, mostly points and the gazetteer) its database should settle near the dev
  database's 0.6 GiB, so expect about 0.9–1.2 GiB for production in steady use. That leaves
  roughly 4.5 GiB available with everything running.
- **The caps follow §21's per-service budget** (production ≤ 4.3 GiB if every service hit its
  cap at once, which an import and a backup at the same moment could approach). They are
  ceilings, not reservations; the host can't satisfy both stacks at their caps together, so
  heavy development work (scale tests, imports in dev) shouldn't overlap production imports.
- **Easy headroom when it gets tight:** once Adam enters data only in production (item 40c),
  the dev `frontend`, `oidc` and `mail` (about 620 MiB) can stay stopped between builder
  sessions. The Ryzen host (32 GB) removes the constraint.

### 21.5 Measured: two parallel lanes beside both stacks (2026-11-23, work-order item P1)

Two worktree lanes (D-98) ran beside the main dev stack (real data), the production stack,
Authentik, Valhalla and the other apps. `free -m` was sampled every 3 s for the whole proof (367
samples):

| Phase | Host `used` | Host `available` |
|---|---|---|
| Baseline (no lanes) | 5,994 MiB | 5,433 MiB |
| Both lanes running `./dev test-quick` at once (each lane: its DB + tools) | — | min 4,048 MiB |
| Peak: lane 1's full stack (gazetteer load, then e2e) with lane 2's DB still up | **7,700 MiB** | **min 3,727 MiB** |

- **Swap** rose from 1,244 to about 1,500 MiB. Both quick suites passed side by side in about
  3 min 53 s each, against 4 min 41 s for one lane alone (the first run also built its image).
- **A lane costs about 0.7 GiB for its tests, and about 1.5 GiB with a full stack and the
  gazetteer loaded.** Lane DBs use `shared_buffers=256MB`. Two full lanes at once would leave
  about 2–2.5 GiB available on this host, close to ORCHESTRATION.md's 2 GiB floor, so one full
  stack plus one test-only lane is the comfortable pair until the Ryzen move.
- **Loading the reference data into a lane** (`./dev load-reference`, 385,097 places from the
  copied cache) takes about 4 min.


### 21.11 Measured: the Android companion's build (2026-12-07, work-order item 44)

`./dev android …` on the Xeon W3565, beside the main dev stack and lane 1, in one container
capped at 2560 MiB without swap (D-310). "Peak anon" is sampled every second from the
container's `memory.stat` (what the JVMs really held); the cgroup's own `memory.peak` also counts
page cache and reaches the cap on long builds without harm.

| Run | Time | Peak anon | Host `available` (min) |
|---|---|---|---|
| First build, Gradle heap 1536 MiB, parallel GC (downloads included) | 323 s | OOM-killed at the cap while dexing dependencies | — |
| Debug APK, cold (build outputs, transforms and build cache cleared; downloads cached), heap 1280 MiB, serial GC | **246 s** | **1,992 MiB** | 4,352 MiB |
| Unit tests (`./dev android test`, 48 tests, compiled before) | 103 s | 1,066 MiB | — |
| Debug APK from an **empty** Gradle cache (downloads included; 2026-12-12) | 439 s | 2,236 MiB | — |
| Unit tests from an empty cache | 286 s | 1,548 MiB | — |
| `./dev android verify-deps` from an empty cache: debug + tests, then release (two runs) | 462 s + 302 s | 2,415 / 2,137 MiB | — |
| Release APK (R8 minify + shrink, warm) | 335 s | not sampled; finished under the cap | — |
| Item 45 (WorkManager added): debug APK from an **empty** cache, verification on (2026-12-13) | 310 s | 1,635 MiB | — |
| Item 45: unit tests from an empty cache (114 tests) | 200 s | 1,247 MiB | — |
| Item 45: `verify-deps` from an empty cache, debug + tests then release (two runs) | 378 s + 349 s | 1,639 / 2,283 MiB | — |

- **Settings that fit** (android/gradle.properties): heap 1280 MiB, serial collector, metaspace
  448 MiB, code cache 160 MiB, one worker, Kotlin compiled in the Gradle JVM, no daemon left
  behind. About 300 MiB of headroom under the cap on a debug build from an empty cache (writing the verification metadata takes most of the rest); a dependency that adds
  much to dexing needs a new measurement.
- **The Gradle cache must be on disk.** A cache on tmpfs (the host's `/tmp`) is charged to the
  container as shmem: an empty one filled 900 MiB of the cap with downloads and the cap killed
  Gradle while dexing, twice. `scripts/android.sh` refuses a cache on tmpfs.
- **Direct buffers:** APK packaging needs more than 96 MiB; 128 MiB works.
- **Disk:** the image is 646 MB of content (1.8 GB unpacked); `var/android/` (Gradle cache and
  debug key) about 1.1 GB per checkout; the debug APK 18.8 MB.
- **CPU:** every native tool (aapt2 from Google's Maven, zipalign, the JDK) runs on the non-AVX
  Xeon.
- Item 45 added WorkManager (with Room, SQLite, Startup): about 12 more dependency components, debug APK 19.4 MB, no change to the settings above; the release run in `verify-deps` is the tightest (2,283 MiB anon of 2,560).
- Keep 2 GiB available on the host: with a lane's tests and the main stack running, a cold
  Android build still left 4.3 GiB.

### 21.10 Measured: map matching (2026-12-07, work-order item 24)

On the Xeon W3565 against the shared Kansas Valhalla (3.9.1, Meili cache at its default), one
synthetic drive: Valhalla's own route from Lawrence to Goodland (597 km), densified to 48,210
points about 12 m apart, jittered by up to 8 m, timed at 25 m/s.

| Thinned points | Requests (windows) | Gaps | Matched length | Time | Valhalla RSS |
|---|---|---|---|---|---|
| 18,691 | 5 (150 km each) | 0 | 596.2 km (road 596.9 km) | 5.3 s | 116 → 205 MiB peak |

Matching runs one leg at a time (lock `map-matching`), so Valhalla's extra memory stays about
100 MiB; a nightly backfill of 20 legs a user is seconds to a few minutes. Real history with
sparse or noisy points will need more requests (failed windows skip ahead, ≤ 400 a leg).

### 21.9 Measured: basic photos (2026-12-06, work-order item 31)

On the Xeon W3565 (no AVX), one photo per fresh process (`VmHWM`; the Django setup alone is
119 MiB), synthetic pictures:

| Upload | Processing | Peak RSS | Stored (display + thumb) |
|---|---|---|---|
| 12 MP JPEG (2.2 MiB) | 0.9–1.7 s | 202 MiB | ≈ 400 KiB + a few KiB |
| 12 MP HEIC (3.8 MiB) | 0.9–1.8 s | 211 MiB | ≈ 400 KiB |
| 48 MP JPEG (8.7 MiB; decoded at 1/2 scale) | 0.8–1.2 s | 202 MiB | ≈ 350 KiB |
| 48 MP HEIC (15 MiB; decoded in full) | 2.5–4.8 s | 459 MiB | ≈ 370 KiB |

The worker decodes one photo at a time (lock `photo-processing`), so photos add at most about
350 MiB over its baseline, inside its 1.5 GiB limit beside an import. Storage is about 0.4 MiB per
photo (the 2048 px WebP dominates): 10 photos on each of 1,000 trips by two contributors is about
8 GB, within the ≈ 10 GB HDD line in the table above. Originals are deleted after processing; a
part file (≤ 40 MiB) exists only while an upload is in progress.

### 21.8 Measured: distance and flight statistics (2026-12-06, work-order item 29)

`tests/scale/distance_scale.py` in lane 1 on the Xeon W3565 (lane 2 running beside it), the same
SYNTHETIC set as §21.7 (460 trips, 930 legs, 7.5 M road vertices, 200 flights), as `travel_app`
under the account's RLS context, rolled back at the end.

| What | Measured |
|---|---|
| Reading the person's legs with their stored route lengths and airport great circles | 0.26–0.31 s |
| Both summaries (distances, flights) | 4 ms |
| The same read measuring every route again (`ST_Length(geom::geography)`) | 13.7 s |

So no cache: the stored `length_m` (measured once at save, D-210) keeps each request well under a
second for a lifetime of driving.

### 21.7 Measured: territory statistics (2026-12-06, work-order item 28)

`tests/scale/territory_scale.py` in lane 2 on the Xeon W3565 (lane 1 running beside it), on the
real boundaries, as `travel_app` under the account's RLS context, all in one rolled-back
transaction: 460 SYNTHETIC trips (300 US and 60 European road trips of 1–3 legs, 300–1500 km
each with a vertex every ~150 m, and 100 two-leg flights between random large airports with
great-circle arcs), 930 legs, 7.5 M road vertices.

| What | Measured |
|---|---|
| `build_territories` | 239 countries, 4,501 states/provinces, 3,235 counties; 52,673 pieces (≤ 128 vertices) in 22 s. `geo_territorypiece` 56 MB, `geo_territory` (simplified outlines) 13 MB |
| Full recompute (`refresh_owner(force=True)`) | 460 trips, 31,604 rows in 49 s (about 52 ms per leg, nearly all in the route ∩ pieces join) |
| Refresh with nothing changed | 0.37 s (inputs loaded in a fixed number of queries, fingerprints compared) |
| The API's stale check (`stale_owners`) over all 460 trips | 0.65 s |
| Aggregation (69 countries, 626 regions, 2,748 counties) | 0.37 s |

So a single edited trip refreshes in well under a second in the worker; a full recompute (after
new boundaries or a rules change) is under a minute for a lifetime of driving. Whole polygons
instead of pieces were not tried at this size: one Natural Earth country is up to tens of
thousands of vertices, which the subdivision exists to avoid.

### 21.6 Measured: boundaries and reverse geocoding (2026-11-24, work-order item 14a-1)

`./dev manage load_boundaries` (D-112) in lane 1 on the Xeon W3565, lane stack up, gazetteer
already loaded; the main checkout's stack and lane 2 running beside it.

| What | Measured |
|---|---|
| Downloads cached in `/bulk/reference` | 66 MB: Natural Earth admin-0 GeoJSON 13.3 MB, admin-1 40.7 MB; Census `cb_2025_us_county_500k.zip` 11.8 MB (shapefile read straight from the zip) |
| Rows | 258 countries, 4,596 states and provinces, 3,235 US counties (and equivalents, incl. Puerto Rico and the island areas) |
| DB | `geo_country` 15 MB, `geo_region` 42 MB, `geo_uscounty` 37 MB (94 MB incl. GiST and TOAST). Lane DB 260 MB → 355 MB |
| Load time | about 25 s for all three from the cache (admin-0 3 s, admin-1 17 s, counties 4 s), plus ~10 s container start; re-runs upsert in the same time. First run with downloads ~95 s (counties then took 60 s, fixed by one coordinate transformation per layer) |
| Peak memory (cgroup `memory.peak`) | loader container 247 MiB; DB container 1,181 MiB incl. page cache; host never below 5.7 GiB available |
| Reverse geocoding | 300 random points (US and Europe): median 9 ms, p95 25 ms, max 130 ms |

Spot checks: downtown Wichita → "near Wichita, Kansas, United States" (Sedgwick County);
Santa Monica pier (just off the 1:10m coast) → US-CA, Los Angeles County; Midtown Manhattan →
"near New York City, New York, United States"; central Tokyo → "near Chūō, Tokyo, Japan" (a
ward GeoNames lists as a populated place); mid-Atlantic → empty label.

### 21.12 Measured: the desktop wrapper's build (2026-12-14, work-order item 46b)

`./dev desktop …` on the Xeon W3565, beside the main dev stack, lane 2's stack and lane 1's
tests, in one container capped at 3 GiB without swap with two compiler jobs (D-470). "Peak anon"
is sampled every second from the container's `memory.stat`.

| Run | Time | Peak anon |
|---|---|---|
| Image, once per Dockerfile change: apt (WebKitGTK and GTK headers) 252 s, Tauri CLI 2.12.6 compiled with two jobs 936 s, unpacking 116 s | 22 min | not capped (`docker build`) |
| Release build from an empty target (504 crates; the first try stopped at the app crate's own compile error, which took 443 s; the rest is the app and the bundle) | about 8 min | 1,338 MiB |
| Release build and `.deb`, deps compiled | 42 s | 627 MiB |
| `./dev desktop check` (clippy over the app) from an empty debug target | 255 s | 1,093 MiB |
| `./dev desktop test` (26 core tests, clippy, rustfmt), cold | 33 s | 350 MiB |

- **Disk:** the image is 2.6 GB unpacked; `var/desktop/` holds the crate cache (267 MB) and the
  release and debug targets (2.7 GB) per checkout; `./dev desktop clean` drops the targets. The
  `.deb` is 3.0 MiB (an 8.5 MB binary).
- **Headroom:** two jobs peak at about 1.3 GiB, well under the 3 GiB cap; `DESKTOP_JOBS=4` should
  fit too but competes with a lane's tests for the four cores.

### 21.13 Measured: the self-hosted regional basemap (2026-12-14, work-order item 46c)

`./dev basemap fetch …` in lane 1 on the Xeon W3565 (go-pmtiles 1.31.2, no AVX needed), against
Protomaps build 20261213/14 (planet 140.4 GB, tiles to zoom 15, Protomaps basemap schema 4.15.2).
Sizes are what `pmtiles extract --dry-run` reports (it reads only the archive's directories), and
the two real fetches matched their dry runs (265 MB and 45 MB).

| Extract | to z6 | to z7 | to z8 | to z10 | to z12 | to z13 | to z14 | to z15 |
|---|---|---|---|---|---|---|---|---|
| World | 45 MB | 191 MB | 566 MB | | | | | |
| Lower 48 states (`-125,24.4,-66.9,49.4`) | | | | 387 MB | 1.9 GB | 4.3 GB | 8.9 GB | 19 GB |
| North America (`-170,5,-50,84`) | | | | | 4.3 GB | 9.0 GB | 18 GB | 36 GB |
| Kansas (`-102.05,36.99,-94.59,40`) | | | | 8.3 MB | 33 MB | 66 MB | 130 MB | 265 MB |
| A 40 km box round Wichita | | | | | | | | 14 MB |

- **Budget check:** Kansas to zoom 15 plus the world to zoom 6 is **310 MB**, well inside the
  28 GB free on the SSD, so those two are fetched without asking. The lower 48 to zoom 13 (4.3 GB)
  fits but is 15 % of the free space on a host whose database budget (60 GB, §21) already doesn't;
  to zoom 14 (8.9 GB), to zoom 15 (19 GB) and anything North American (9 to 36 GB) wait for
  Adam's yes and, for the large ones, the Ryzen host. The fetch command's default limit is 1000
  MB, so those need `--allow-large`, and a free-space check (extract plus 2 GB) can't be
  overridden.
- **Time:** the Kansas fetch took 13 s of extraction at 20 MB/s (the whole command 51 s with the
  container starts and the 14 MB of fonts and sprites); the world to zoom 6, 39 s in all. The
  planet's range reads cost the same per byte, so the lower 48 to zoom 14 is about 8 minutes.
- **Memory:** the pmtiles container peaked at 377 MiB reading the lower 48's zoom 14 directories
  (3.7 M entries); the command caps it at 3 GB (`BASEMAP_PMTILES_MEM`).
- **Serving** (the view alone, warm page cache, bytes straight from the file): 1.1 ms for a 16
  KiB range, 1.6 ms for 64 KiB, 5.4 ms for 1 MiB. Each request also pays the app's session
  lookup like every other endpoint. A map view of Kansas at zoom 7 and then 11 made 47 range
  requests and no third-party request (`./dev e2e --basemap`).
- **Disk:** fonts (four Noto Sans stacks) and sprites (light and dark): 14 MB, from a 6.4 MB
  download.
- **Frontend:** the style generator and PMTiles reader are a separate chunk loaded only when
  the self-hosted basemap is on; the default setup's bundle is unchanged apart from the small
  decision logic.
