# Roadmap

Only the orchestrator and the planner edit this file. Status values: todo · in progress · done · deferred · blocked.

## Work order

> **Execution order (2026-11-23, planner, for parallel lanes, D-98). Adam's priorities are unchanged: go-live first, then 14c, 21, 27 …**
> Done: 14, 14b, 40a, 40b. Next, **P1** alone in the main checkout. After it is verified, two lanes:
> - **Lane A, the go-live chain:** **40c-1** (build, in a lane) → **40d** → **40c-2** (deploy and final copy; main checkout) → Adam's first sign-in → **40c-3** (handover; main checkout) → **41a** → **42a** (only if 41a finds blockers) → **pause: 41a's findings + the exposure "go"** → **40e** (main checkout) → **4** (main checkout; needs G-2's backup). 40d and 40c-2 may swap if Adam's Authentik values arrive first.
> - **Lane B, beside it:** **14c-1** → **14c-2** → **21a** → **21b** → **27** → **Review pause B** (after 40e: Adam reviews 21 and 27 in production, where his data is) → 11 → 12 → **Review pause A** → 15 → 16 → 18 → 19 → 22 → 23 → 24 → 14a → 28, then 29–46 in number order (40 and 41 are the rest of T38 and the full final review).
> - **Expected pairs:** 40c-1 ∥ 14c-1 · 40d ∥ 14c-2 · while Lane A waits on Adam (Authentik values, first sign-in, the "go"), its slot takes Lane B's next pairable item (27, 21a) · 41a beside 21b (reviewers don't count) · after pause B: 11 ∥ 32a and 12 ∥ 30 (both pulled forward as frontend-only partners).
> - **Rules:** pair only by the footprint rule (key below the questions). When the next item can't pair with the running one, the free lane takes the first later item that can, but never one that waits on a pending review pause or changes what that pause reviews. `main-checkout` items run with no other builder and no merges: drain the lanes first (unless Adam approves L-1). From 41a's start until 40e's smoke passes, merge only Lane B items with no backend footprint, so 40e deploys what 41a reviewed. A pause stops new dispatches in both lanes (unless Adam approves L-2); running lanes finish; pauses that coincide go to Adam in one message.
> - **After pause A** (provisional; the planner re-pairs at each review pause): most items change the API, so under the current rule pairs come mainly where one side is frontend-only, docs or Android: 16 ∥ 18, 23 ∥ 24 (if 24 needs no migration or API change), 44–45 beside items 33–39 once 32b is done, 46b or 46c beside a backend item. L-4 would allow more.
> - **Three lanes after the Ryzen move** (about mid-January, Q-2): a third lane fits where two frontend, Android or docs items can sit beside one backend item: 11 ∥ 32a ∥ 30, 16 ∥ 18 ∥ 46b, Android beside phase 8. The rule then holds across all three (at most one with `migrations` or `api`).
>
> Location tracking (item 8's last step) stays on hold; when it resumes, it deploys the production stack's `ingest` (40a), never dev's. Earlier orders are in the changelog.
>
> **Go-live gates:** 40a waits for G-1; 40c's handover for G-3 and G-4; 40e for G-2's backup, 41a's blockers fixed, and Adam's "go" plus his tunnel change; item 4 for G-6. Adam pastes the Authentik client secret and `AGE_RECIPIENT` into `.env.prod` himself. From 40c's final copy on, Adam enters data only in production. Family members sign in only after 40e. If answers are missing when an item needs them, run 21 and 27 meanwhile.
>
> **Questions for Adam (2026-11-18). All PROPOSED: not approved until Adam answers. Recommended defaults in bold.**
> - **G-1 Separate production stack (40a):** its own compose project, DB volume and `.env.prod`, web on `127.0.0.1:8784` (dev keeps :8780 and :5173), bulk storage outside the repo on the SSD, deployed only from pushed `main`. This amends D-28's port and needs a CLAUDE.md environment-note update. **Yes.** **Answered 2026-11-18 by the orchestrator under Adam's delegation: yes.**
> - **G-2 Backups before go-live (40b, 40e):** go-live requires `AGE_RECIPIENT` and one encrypted production backup whose restore test passes. It sits on the same SSD until the NAS pull exists. **Yes, and send the age1 public key now:** the trips typed into dev exist only there, with no backup. **Answered 2026-11-18 by the orchestrator under Adam's delegation: yes; Adam still has to supply AGE_RECIPIENT.**
> - **G-3 Handover method (40c):** the first Authentik sign-in creates an empty account. An owner-only command then moves that Authentik login onto the old dev-admin account, so every row stays put, and deletes the empty account. Accounts are never matched by email. **Yes.** **Answered 2026-11-18 by the orchestrator under Adam's delegation: yes.**
> - **G-4 Sign-in test before exposure (40c):** over an SSH port-forward to localhost (Q-8's method), which needs a temporary second redirect URI `http://localhost:8784/auth/callback` in the Authentik provider, removed at go-live. **Yes.** If no, the first real sign-in and the handover happen right after exposure. **Answered 2026-11-18 by the orchestrator under Adam's delegation: yes; Adam adds the temporary redirect URI in Authentik.**
> - **G-5 Second-factor check (40c):** refuse sign-ins whose Authentik ID token shows no second factor (`amr`), if Authentik reports one. This is defence in depth if the flow is ever misconfigured. **Yes.** **Answered 2026-11-18 by the orchestrator under Adam's delegation: yes.**
> - **G-6 Dev cleanup (item 4, deleting real data):** delete the dev copy of the real data (dev DB volume and `var/bulk` raw archive) once production's copy is verified and backed up. Export files in `data/private/` are untouched. **Yes.** **Answered 2026-11-18 by Adam: keep the GPS Timeline import (never delete its raw file, batch 33's raw file in dev bulk); anything else in dev may be deleted.**
> - Still open from earlier: D-89 to D-93 (**yes** to all).
>
> **Questions for Adam (2026-11-23, parallel lanes). All PROPOSED: not approved until Adam answers. Recommended defaults in bold.**
> - **L-1 Lanes beside main-checkout items:** may a worktree lane keep building (its merge waits) while 40c-2, 40c-3, 40e or item 4 runs in the main checkout? Worktree stacks never touch real data. **Yes, while free RAM stays above 2 GiB.** Until answered, drain the lanes first. **Answered 2026-11-23 by Adam: yes (default).**
> - **L-2 The go-live pause:** while Lane A waits for the exposure "go", may Lane B keep dispatching? **Yes; Review pauses A and B still stop both lanes.** Until answered, the pause stops both. **Answered 2026-11-23 by Adam: yes (default).**
> - **L-3 Conflicts in shared files:** may the orchestrator resolve rebase conflicts confined to the uncounted shared files (key below) itself, sending only code conflicts back to the builder (amends ORCHESTRATION.md)? **Yes.** **Answered 2026-11-23 by Adam: yes (default).**
> - **L-4 Two API items at once (amends D-98):** from Review pause A on, allow two items that both change the API, or add migrations in different apps, with the later merge regenerating openapi.json and the client after its rebase? Most later items change the API, so the current rule often leaves one lane idle. **Yes, if the go-live-period merges go smoothly.** **Answered 2026-11-23 by Adam: yes (default).**
> - **L-5 Production deploys after 40e:** the orchestrator runs `./dev prod deploy` (it backs up first) after each verified merge that changes the app, so Adam and the family see work as it lands? **Yes; batch them instead if Adam prefers fewer restarts.** **Answered 2026-11-23 by Adam: yes (default).**

Tiers (D-301, 2026-12-12): [S] Sonnet medium (builder-medium), [M] Sonnet high (builder-high with model sonnet), [H] Opus high (builder-high), [X] Opus xhigh (builder-xhigh), [R] Opus xhigh (reviewer-xhigh); the orchestrator moves a kind of work one step up after rework and down after clean merges (docs/ORCHESTRATION.md). Task IDs (T1…T46) and finding numbers (#1…#16) are from the 2026-10-21 audit; their descriptions and dependencies are in the Task reference below. Each item is one dispatch unless noted.

**Footprints (D-98).** Each open item lists the areas it changes. Backend apps go by name (`trips`, `history`, …). `core` is split into `core.policy` (policy.py, the permission-matrix tests, permissions.md §6.3), `core.jobs` (job runner and schedules) and `core.web` (exposure guard, login wall, middleware, rate limits). `config` means settings and URLs. Frontend areas are `fe:<folder>` under `frontend/src/`, plus `fe:pwa` (Vite config, manifest, service worker, `index.html`); other top-level dirs go by name. Flags: `migrations`; `api` (changes openapi.json); `main-checkout` (real dev data, the main dev stack or the production stack: runs in the main checkout with no other builder running and no merges until it reports). Not counted: the shared docs every item updates (PLAN.md, phases.md, decisions.md, NEXT-<item>.md, the About page's credits) and one-line registrations in `config/api.py`, `pages/routes.tsx`, the shell menus and `e2e/smoke.mjs`. Expect small rebase conflicts there, and renumber clashing decisions at merge (as D-94 became D-95). "(?)" marks a low-confidence guess. A builder that has to leave its footprint says so in its report.

1. **[M] Stage 0 housekeeping** (details below). Skip it if already done.
   - Status: done (2026-11-10)

   **Item 1 details: Stage 0 housekeeping**
   1. **Restructure PLAN.md** (it's ~35k tokens):
      - It becomes an index of 400 lines or fewer: status, a pointer to ROADMAP.md, open questions, one line per decision, and links to the docs.
      - Move §3–§22 to `docs/design/<area>.md`, and §1 plus the facts register (§26) to `docs/research/`.
      - Merge the decisions log into `docs/decisions.md`, keeping the entries already there.
      - Verify that every old heading appears in exactly one new file, and that the word count, excluding the new index, is within 2% of the original. Report both checks.
   2. **Enrich docs/ROADMAP.md** with each task's description and dependencies from STATUS.md, without changing the order or tiers. Then delete STATUS.md without committing it.
   3. **Add deny rules in `.claude/settings.json`** for reading `frontend/src/api/generated.ts`, `frontend/dist/`, minified bundles, and lockfiles. Verify the rule syntax in the docs first.
   4. **T1:**
      - write `docs/timeline-export.md`;
      - fix the doc drift from findings #3 and #11;
      - record that the current mobile tabs are interim.
   5. **T3:**
      - raise the Vite dev container's memory limit;
      - make the browser smoke test clean up its import batch;
      - hide the desktop search box until it's wired up.
   6. **Finding #12:** pin the Python, Node, and PostGIS base images to exact versions at least 14 days old.
   7. **T46:**
      - Make the permission matrix stop rebuilding its fixture for every case, without weakening anything: all 315 cases must still run and pass.
      - Mark slow tests with a `slow` marker and add a quick-suite command that excludes them.
      - Report before and after timings.
   8. **Finish:** full suite, lint, and type checks green; commit and push.
2. **[X] T4 + T2:** account privacy, and the database-backed rate limiter. Tests must cover concurrent requests.
   - Status: done (2026-11-11)
3. **[M] T5:** a 500 MB–1 GB synthetic import test. Record time, peak memory, and database growth. If it's over budget or fails: ESCALATE.
   - Status: done (2026-11-17). 1 GB passes: worker peak 272 MiB of 1,536; import 16 min; +1.24 GB DB, about 347 B/point. Re-run with `./dev import-scale-test`.
4. **[H] T11 re-planned: real data out of the dev stack.** Adam imported his Timeline through the dev app on 2026-11-18 (batch 33, 193,009 points), so there is nothing left to import. The count check and the backup moved to 40b, and the synthetic-data wipe became 40b's pruning of the production copy.
   - Preconditions, all checked first:
     - 40c's handover is verified;
     - a production backup has run (G-2);
     - production's raw-file checksums match the dev originals;
     - Adam approved G-6 (deleting real data is on CLAUDE.md's stop-and-ask list).
   - Reset the dev DB volume and delete the dev bulk directory's contents (`var/bulk`, D-84), so dev holds synthetic data only again (D-67's intent), **except the GPS Timeline raw import file(s) (batch 33's raw file), which Adam said must stay (G-6)**: keep them byte-identical (checksum before and after), moving them only within var/bulk if needed. Never touch `data/private/`.
   - Afterwards: `./dev up`, migrations, `./dev e2e`, the quick suite and `./dev restore-test` pass on the empty dev stack. The mock `dev-admin` login now opens an empty account.
   - Footprint: the main dev stack (DB volume), `var/bulk` (real data). Flags: main-checkout. After it, only production-stack work needs the main checkout.
   - Status: todo (re-planned 2026-11-18; G-6 answered)
5. **[H] T6:** raw-history map. ← my history becomes viewable
   - Status: done (2026-11-11)
   - **5a. [H] T6 follow-ups:**
     - a per-day grid roll-up so z0–6 tiles stay fast with millions of points;
     - a spatial key for segment tiles;
     - make the e2e upload check verify its own upload, not an earlier one.

     Run after item 3 has measured tile timings at 500 MB–1 GB. Then run `./dev restore-test` once the disk is fixed, to confirm the generated `tile_key` column restores.
     - Status: done (2026-11-18)
6. **[X] T18 core:** the permission-critical trips API, with endpoint tests for every role and visibility rule.
   - Status: done (2026-11-11)
7. **[X] T7:** tracker endpoints, built and tested locally.
   - Status: done (2026-11-16)
8. **[X] Tracker exposure, under all of these conditions:**
   - Route only the tracker paths. Every other path on that hostname returns 404 at the proxy until go-live.
   - The exposed service runs with production settings: DEBUG off, allowed hosts set, HTTPS only, HSTS, security headers.
   - Before exposure, all of these are in place:
     - the T2 rate limiter on these paths;
     - per-device write-only tokens, hashed at rest and revocable;
     - a request size cap and strict schema validation;
     - plausibility flags for impossible speeds or jumps;
     - responses that return no data;
     - logs that never contain tokens.
   - Use the same public path my existing sites use. If it passes through Cloudflare's proxy or Tunnel, say so, because Cloudflare can then see the location payloads in transit.
   - Show me the proxy change and the exact DNS record, and apply the change only after I reply "go". I add the DNS record myself.
   - Test from outside the LAN with a test token, then revoke it.
   - Walk me through setting up my phone with the setup guide and QR code. ← the bake-off starts
   - Status: on hold (Adam, 2026-11-19). The route is live and the outside test passed, including revocation. Colota's posts are refused (400 "_type missing": Colota apparently isn't sending OwnTracks format; Adam hasn't checked its Request format setting). The ingest service is stopped. To resume: check Colota's format, fix the parser if needed, then deploy the production stack's `ingest` (40a moves it there), so points land in production. 40d fixes the smoke test's expectations for Cloudflare's robots.txt and 404s. Device tokens carry over in 40b's copy.
9. **[H] T8:** nightly jobs that cover all users under RLS.
   - Status: done (2026-11-18)
10. **[M] T12 + T13:** flight datasets, the import template, and the conversion. Use my spreadsheet if it's present; otherwise synthetic data.
    - Status: done (2026-11-19, synthetic data; Adam's spreadsheet not yet provided)
11. **[M] T14 + T15:** flights on the map, grouping into trips, and dedupe against Timeline. ← my flights become viewable
    - Footprint: `flights` (grouping), `trips` (trips and legs from flights), `history` (dedupe against FLYING segments), fe:map (flight arcs), fe:flights (new: grouping review). Flags: api, migrations (?).
    - Status: done (2026-12-06; D-123; synthetic data until Adam's spreadsheet)
12. **[M] T10:** coverage report, without the trip comparison.
    - Footprint: `history` (coverage report), `core.jobs` (daily job), `tracking` (?), fe:history (bake-off page). Flags: api, migrations (?).
    - Status: done (2026-12-06; D-140; trip comparison waits for item 22; coverage backfilled in dev)
    - **→ Review pause A:** history, flights, and tracking are live. I'll try them.
13. **[H] The rest of T18:** tags, stops, notes, media, tracks, the routes listing, bulk edit, duplicates/join/merge, leg reorder and list filters. Make sure a removed participant can no longer edit or delete their notes and tracks, matching the leg rule from item 6. Apply Adam's answer to Q-16.
    - Status: done (2026-11-19)
14. **[M] T26 part 1: GeoNames gazetteer and finding a stop by city name.** Adam's priority, 2026-11-18.
    - **Loader:** GeoNames populated places, plus country and admin-1 names, from a pinned, SHA-256-checked download with a generic User-Agent. Follow item 10's reference-data pattern (`DatasetVersion`, cache in `/bulk/reference`, D-88).
      - Start from cities500 worldwide. Small US towns matter (Kansas), so consider the US populated places below 500 people if disk allows, and record the sizes.
      - A trigram or prefix index; `pg_trgm` is a trusted extension, so the owner role can create it in a migration.
    - **API:** `GET /reference/places?q=`, the same shape and limits as `GET /reference/airports`, ranked by population, with admin-1 and country. Behind the login wall. Nothing leaves the server (D-20, rule 13).
    - **UI:** a "find a city" option in the stop editor, beside map click, airport and coordinates (D-90 (5), frontend-patterns.md). The chosen place fills the stop's name and point. Both shells.
    - **Credits:** CC BY 4.0 on the About page; licenses.md, facts register, phases.md 6.1 (partial).
    - **Tests:** the loader on a SYNTHETIC fixture, ranking and limits, API auth, the picker. The e2e adds a stop by city name.
    - **Out:** Natural Earth, Census counties and reverse geocoding (item 14a).
    - Status: done (2026-11-18)
    - **14a. [M] T26 part 2: Natural Earth and Census boundaries + offline reverse geocoding.** Two dispatches (split 2026-11-24 so part 1 can run beside 42a).
      - **14a-1 [M] geo only:** Natural Earth admin-0/1 and Census county loaders, same pattern as item 14 (pinned snapshot + SHA-256, D-94), plus a reverse-geocoding service ("near <town>, <state>", phases.md 6.1, D-20) with tests. No `trips` or frontend change. Its merge waits until 40e's smoke passes (backend freeze).
        - Footprint: `geo`. Flags: migrations (?).
        - Status: done (2026-12-06; D-112; `load_boundaries` run in dev; production needs `./dev prod manage load_boundaries` after its next deploy)
      - **14a-2 [M] stop names:** use the service for offline stop names in `trips` and the stop editor. Runs before item 28 (territories), which needs the boundaries.
        - Footprint: `trips` (offline stop names), fe:trips (stop editor). Flags: api (?).
        - Status: done (2026-12-06; D-170; `geocode_places` run in dev; production needs `./dev prod manage geocode_places` after its next deploy)
    - **14b. [M] Stop and leg notes.** Adam's request, 2026-11-18; runs right after item 14.
      - A free-text `notes` field on each stop and each leg (new migration), edited by whoever can edit that stop or leg (travel.core.policy), readable by whoever can see it, like `Trip.notes`. Private: never in public snapshots (permissions.md §6.5).
      - API schemas, OpenAPI + client regenerated; the stop and leg editors and the trip page show and edit them in both shells.
      - API + RLS tests per actor; matrix note if anything changes. Add Notes columns for stops and legs to the spreadsheet design (trip-sheet.md §28) and the template.
      - Not in scope: family members' own per-stop/leg contribution notes (decided 2026-11-18: not now).
      - Status: done (2026-11-18)
    - **14c. [H] Trip spreadsheet importer** (D-95, docs/design/trip-sheet.md §28; Q-18 to Q-21 answered). Two dispatches (split 2026-11-23). Runs in Lane B beside the go-live chain; it never delays a Lane A item (Adam, 2026-11-18: notes first, then go-live).
      - **14c-1 [H] backend:** parser (add defusedxml), resolvers (gazetteer, airports, coordinates), the `trip_sheet` upload kind and worker step, new tables with RLS, matrix rows, preview/commit API and CLI, with API and RLS tests. Stay out of `accounts` and `config` so it can run beside 40c-1.
        - Footprint: `trips`, `history` (upload kind, worker), `geo` (gazetteer exact match) (?), `core.policy`, backend requirements. Flags: migrations, api.
        - Status: done (2026-11-24)
      - **14c-2 [H] preview UI:** upload, per-tab outcome and diff, problems by tab/row/column, the unticked "create these people" option (Q-20), commit and 409 handling, both shells; e2e upload of a SYNTHETIC sheet.
        - Footprint: fe:tripsheet (new), fe:upload, fe:trips (query invalidation only) (?). Flags: none.
        - Status: done (2026-11-24)
15. **[H] T9:** home-period detection. It also builds every home-period endpoint (suggestions; confirm, edit, reject; manual create and edit with the gap/overlap validation), so item 16 is frontend-only and can run beside item 18.
    - Footprint: `history` (home periods, detection), `core.jobs`, `core.policy` (?). Flags: api, migrations (?).
    - Status: done (2026-12-06; D-160; history 0016 tightens Viewer writes; `home_periods` run in dev: 7 home and 1 long-stay suggestions on the real history)
16. **[M] T9:** the review UI and manual entry, on item 15's endpoints.
    - Footprint: fe:homes (new), fe:map (pin) (?). Flags: none.
    - Status: done (2026-12-06; D-190; /app/homes)
17. **[M] T17:** Valhalla with a Kansas extract. Check free disk first.
    - Status: done (2026-11-19)
18. **[X] T20 core:** trip detection and data integrity, including the locking of confirmed trips.
    - Footprint: `history` (detection runs), `trips` (candidates, review flags, rejected candidates, locking), `flights` (matching), `core.jobs`, `core.policy` (?). Flags: migrations, api (?).
    - Status: done (2026-12-06; D-200; trips 0010 + flights 0005 applied in dev; nothing detected in dev until a home period is confirmed)
19. **[H] T20:** the review queue.
    - Footprint: fe:review (new), `trips` (review actions) (?). Flags: api (?).
    - Status: done (2026-12-07; D-230; /review; undo and "apply the sheet version" not built)
20. **[H] T19 session 1:** catalog UI architecture plus `docs/design/frontend-patterns.md`.
    - Status: done (2026-11-19)
21. **[M] The rest of T19,** following the patterns doc (2 dispatches, frontend-patterns.md §8).
    - **21a [M] the list as a working tool** (§8): keyboard navigation, bulk bar, paging, more filters, the header search.
      - Footprint: fe:trips (list, filters, selection store), fe:shells (header search, shortcut help), fe:map (selection highlight). Flags: none.
      - Status: done (2026-11-24; the status filter waits on the enum-name fix)
    - **21b [M] the trip page complete** (§8), plus 14b's leftover: participants edit the notes on their own contributed legs in the UI (the API already allows it). Also (added 2026-11-24): rename the trip status enum in the OpenAPI schema (`TripStatus`; it clashes with `FlightRecord.Status`, so the generated type is wrong), regenerate the client, and add 21a's left-out trip status filter. Builds now; merges after 40e (backend freeze).
      - Footprint: fe:trips (trip page, leg form, tags page), `trips` (`PATCH /persons`, purposes), `geo` (`GET /reference/airlines`), `core.policy` (API tests per actor). Flags: api.
      - Status: done (2026-12-06; D-113; accounts migration 0005 tightens person_update RLS; TripStatus enum + client regenerated)
    - **→ Review pause B:** the desktop catalog UI, once 21, 27 and 40e are done (Adam reviews in production).
22. **[M] T20 polish,** plus the T10 trip comparison.
    - Footprint: `history` and `trips` (detection tuning), fe:review, fe:history (trip comparison on the bake-off page). Flags: api (?).
    - Status: done (2026-12-07; D-250; trips 0011 applied in dev; detection algorithm trips-v2)
23. **[H] T21:** vehicles.
    - Footprint: `vehicles`, `core.policy`, fe:vehicles (new), fe:trips (leg vehicle picker). Flags: migrations, api.
    - Status: done (2026-12-07; D-240; vehicles 0003 applied in dev)
24. **[M] T22:** map-matched routes.
    - Footprint: `routing` (trace_route), `trips` (frozen map-matched versions), `core.jobs`. Flags: migrations (?), api (?).
    - Status: done (2026-12-07; D-270; trips 0012 applied in dev; Kansas extract only until the NA build)
25. **[M] T23 + T24:** routing proxy and manual trips. Without an ORS key, use Valhalla only and leave the ORS fallback stubbed.
    - Status: done (2026-11-18)
26. **[H] T25 core:** the drag editor, ported from gpx.studio (MIT, with attribution).
    - Status: done (2026-11-18)
27. **[M] T25 polish:** item 26's leftovers.
    - an anchor popup;
    - touch;
    - `Route.sources` in the version list;
    - re-proposing expired spans instead of resending them as drawn points.

    It runs before Review pause B, which reviews the desktop catalog including the route editor.
    - Footprint: fe:routing (editor, version list). Flags: none (the routes API already returns `sources`; `api` only if re-proposing needs a backend change (?)).
    - Status: done (2026-11-24; D-106; real-device touch test at Review pause B)
28. **[H] T27:** territory stats.
    - Footprint: `geo` or a new stats app (the `territory_visit` cache) (?), `trips` (participation, read only), `core.jobs` (rebuild), fe:stats (new). Flags: migrations, api.
    - Status: done (2026-12-06; D-180; territories built and rebuilt in dev; production needs `load_boundaries`, `build_territories`, `rebuild_territories` after its next deploy)
29. **[M] T28:** distance and flight stats.
    - Footprint: item 28's stats app, fe:stats. Flags: api.
    - Status: done (2026-12-06; D-210; distances from stored route lengths, no cache)
30. **[M] T29:** mobile features. Decide the final mobile tabs here. Pulled forward to run beside item 12 after Review pause B (frontend-only; depends only on T18 and T19).
    - Footprint: fe:shells (mobile shell, final tabs), fe:trips (mobile variants) (?), fe:map (?). Flags: none.
    - Status: done (2026-12-06; D-150: mobile tabs Map / Trips / History / Me; real-device check in Adam's review batch)
31. **[H] T31:** basic photos. Tests must prove no EXIF, XMP, IPTC, maker notes, or HEIC metadata survive.
    - Footprint: `media`, `core.jobs` (orphan sweep), `config` (limits) (?), fe:trips (photos, cover), fe:upload (?). Flags: api, migrations (?).
    - Status: done (2026-12-07; D-220; media 0004 applied in dev)
32. **T30 + T32,** split 2026-11-23 into two items with different dependencies.
    - **32a [M] T30 PWA polish:** install, offline shell, iOS meta, tested over Q-8's SSH port-forward (answered: (a)). Pulled forward to run beside item 11 after Review pause B.
      - Footprint: fe:pwa, fe:platform (?). Flags: none.
      - Status: done (2026-12-06; D-130; real-device install test for Adam after a production deploy, docs/pwa.md)
    - **32b [H] T32 upload docs and bearer-token photo upload** (after item 31). [H]: auth surface, reusing item 7's hashed, revocable token pattern.
      - Footprint: `history` (uploads), `media`, `accounts` (tokens) (?), docs. Flags: api, migrations (?).
      - Status: done (2026-12-07; D-290; per-device `upl_` tokens on /devices, photo upload only)
33. **[H] T34:** roles and contributions.
    - Footprint: fe:trips, `trips`, `core.policy`. Flags: api (?), migrations (?).
    - Status: done (2026-12-08; D-300; trips 0013 makes Viewer-owned trips read-only, applied in dev)
34. **[X] T35:** the merge tool.
    - Footprint: `trips`, `core.policy`, fe:trips. Flags: api, migrations (?).
    - Status: done (2026-12-12; D-320; trips 0014 applied in dev)
35. **[H] T36:** transfers.
    - Footprint: `trips`, `vehicles`, `core.policy`, fe:transfers (new) (?). Flags: migrations, api.
    - Status: done (2026-12-13; D-360; trips 0015 applied in dev)
36. **[X] T33 core:** request access, the auth flows, and abuse protection.
    - Footprint: `accounts`, `core.web` (public routes, rate limits), `config` (Turnstile, email), backend templates (landing), fe:landing (?). Flags: api, migrations (?).
    - Status: done (2026-12-13; D-330; off in production until Adam turns it on; accounts 0007 applied in dev)
37. **[H] The rest of T33.**
    - Footprint: `accounts` (push subscriptions, invites), fe:platform (notifications), fe:pwa (push in the service worker). Flags: api, migrations (?).
    - Status: done (2026-12-13; D-370; accounts 0008 applied in dev; production sends email only until Adam adds a VAPID key)
38. **[X] T37 core:** the public snapshot builder, privacy-zone clipping, consent, and leak tests.
    - Footprint: `public`, `core.policy` (`travel_public`), `core.web` (public routes), `config` (URLs), `history` and `trips` (snapshot sources, read only). Flags: migrations, api (?).
    - Status: done (2026-12-14; D-420; public 0002 applied in dev; sharing off in production until Adam turns it on)
39. **[H] The rest of T37.**
    - Footprint: `public`, backend templates, fe:trips (sharing settings) (?). Flags: migrations (?), api (?).
    - Status: done (2026-12-14; D-440; accounts 0011, public 0003 applied in dev)
**Family go-live slice (40a–40e, 41a, 42a; planned 2026-11-18).**
- **Goal:** Adam and a few family members sign in at https://travel.adamcasada.com through Authentik with 2FA and add trips.
- **Adam's decisions:**
  - trips.adamcasada.com redirects to travel.adamcasada.com;
  - Adam creates family accounts in Authentik (group `travel-users`), and they become Members;
  - request access (T33) stays later;
  - dev-admin's data moves to Adam's real account.
- **What waits until after go-live, and why:**
  - Items 36–37 (T33), apart from the account-to-person link pulled into 40c: Adam makes accounts himself.
  - Items 38–39 (T37) and the §6.5 snapshot allowlist: no public renderer routes (`/t/`, `/u/`, `/pm/`) exist. 41a confirms the anonymous surface is only the landing page, auth, SPA static files, `/healthz` and the ingest paths, and trips stay unpublishable until T37.
  - The rest of T38 (item 40).
  - The full review (item 41).
- **What can't wait:** all of auth.md §7.7 is in 40a.
- **Why a separate production stack (G-1):** today one Postgres holds Adam's real data and also takes the builders' WIP migrations (`./dev up` migrates from mounted code), the test databases, the e2e and scale-test writes, and the restarts. Its dev web is DEBUG runserver, and anyone on the LAN can sign in at the mock provider as `dev-admin`. Family data must never share that.
- **How real data moves:** a dump and restore of the whole dev DB into production's empty DB, then pruning the copy. This beats a per-user export or re-entering trips, which would need new code and lose the hand-entered trips.
- **Why the handover rebinds the identity instead of moving rows:** raw points and raw files reject UPDATE (D-49), so ownership can't move row by row. Keeping the old account id leaves every row in place.

40a. **[X] Production stack, separate from dev (G-1 answered: yes).**
   - **Project:** its own compose project (e.g. `travel-history-prod`) with:
     - its own DB volume;
     - `.env.prod` (0600; freshly generated DB passwords and secret key; Adam adds the OIDC secret and `AGE_RECIPIENT`);
     - a bulk directory outside the git working tree, so `git clean` can't reach it. It sits on the SSD for now and moves to the new HDD together with D-84's move.
   - **Deploys:** only from a clean, pushed `main`, with the image tagged by commit. Add `./dev prod deploy|migrate|manage|psql|logs|ps|backup-now|restore-test|smoke`. Migrations run as the owner.
     - No source mounts, runserver, mock OIDC, Mailpit or Vite.
     - No dev command reaches the prod DB.
   - **Services:**
     - web: gunicorn plus the production SPA build, on `127.0.0.1:8784` only, with no LAN binding;
     - worker;
     - backup: unchanged, so it refuses to run without `AGE_RECIPIENT`;
     - `ingest`: moves here, profile `tracker`, and stays stopped while tracking is on hold.
   - **Hardening:** auth.md §7.7 complete, enforced at startup like `ingest` (D-85 (3)):
     - DEBUG off, explicit ALLOWED_HOSTS;
     - behind the TLS proxy, with SSL redirect and secure cookies;
     - HSTS once the scope is `all`;
     - CSP, nosniff, Referrer-Policy;
     - `RATELIMIT_CLIENT_IP_HEADER=CF-Connecting-IP`;
     - per-IP rate limits on `/auth/login`, `/auth/callback` and `/`.
     - `TRAVEL_PUBLIC_SCOPE` stays `tracker` until 40e.
   - **trips.adamcasada.com:** answers a permanent redirect to the same path on travel.adamcasada.com. It is app-level, tested, and not an open redirect; ingest paths are unaffected.
   - **Dev:** the dev stack can never answer a public host name (verify the DEBUG guard; empty dev `TRAVEL_PUBLIC_HOSTS`).
   - **Landing page:** offers only "Sign in" until item 36.
   - **Memory:** measure free RAM with both stacks, Authentik and Valhalla running. Set production memory caps and record them in resource-budget.md §21.
   - **Tests:** unsafe production settings refuse to start; the redirect; the auth-route rate limits; `./dev prod smoke` (headers, every private path refused anonymously) against the empty stack.
   - **Docs:** the builder records the decision (stack, port, bulk location) as pending Adam. Must not touch the dev DB or its data.
   - Status: done (2026-11-18)
40b. **[X] Move the real data into production: tool and rehearsal (G-2 answered: yes).**
   - **Command:** `./dev prod import-from-dev`, repeatable and run as the owner role.
     - It refuses if the two DBs' applied migrations differ, and forever once any production account has a real (Authentik) identity.
     - It replaces production's DB with a dump of dev's, piped with no dump left on disk.
     - It copies the raw-archive files that surviving rows reference into production's bulk directory, verifying each SHA-256.
   - **Pruning, on the copy only (the dev original is untouched until item 4):**
     - every account except `dev-admin` (`dev-member`, `dev-outsider`, scale-test or e2e throwaways), with all their rows;
     - `dev-admin`'s synthetic rows: batches from SYNTHETIC fixtures, item 10's synthetic flight records, e2e leftovers;
     - sessions, the job queue, rate-limit counters and the routing cache.
     - It prints a dry-run inventory per account and table first.
     - It keeps batch 33, Adam's trips, legs, stops, persons and route versions, tracker points and device tokens, and the reference data.
   - **Verify:** `dev-admin`'s per-table counts equal dev's; batch 33 has 193,009 points; policy and `app` function counts match; raw checksums pass.
   - **Backup:** with `AGE_RECIPIENT` set, `./dev prod backup-now` writes an encrypted backup with the real data, and the throwaway-key restore test passes against production. Without the key, finish everything else and leave this gate open.
   - **Tests:** the tool against scratch containers with SYNTHETIC data, including pruning and refusals.
   - **Rehearsal only:** the final copy runs in 40c, right before Adam signs in, so whatever he enters in dev until then carries over.
   - Status: done (2026-11-18) except the G-2 backup gate: `./dev prod backup-now` with the real AGE_RECIPIENT waits for Adam's key
P1. **[H] Parallel readiness (Adam, 2026-11-23; D-98).** Runs alone, in the main checkout, before any parallel lane.
   - Fix the pre-commit hook inside git worktrees: gitleaks must scan the staged changes there too (mount the common git dir). Test it in a scratch worktree with a planted fake secret, which must be refused; remove the worktree after.
   - `./dev` in a worktree: derive a distinct compose project name and port block from the worktree (for example `TH_LANE=<n>` → ports 8790+, 5180+), so `./dev up`, `test`, `test-quick`, `lint`, `manage`, `e2e` work in two worktrees at once beside the main stack.
   - Worktree stacks get their own DB volume and bulk directory under the worktree (`var/`), never the main `var/bulk` or the dev DB volume. Refuse `./dev prod …`, `restore-test` and `import-from-dev` from a worktree.
   - `./dev lane new <item>` / `./dev lane rm <item>`: create a worktree at `../travel-history-lanes/<item>` on branch `item/<item>` with its `.env` (copied from `.env.example`, never from the real `.env`), and tear it down (stack, volumes, worktree; refuse if the branch isn't merged unless `--force`).
   - Lane stacks need public reference data for the e2e (gazetteer, airports) and Valhalla for its routing step. Seed a lane's `var/bulk/reference` by copying only the main `var/bulk/reference` (public downloads; never `raw/` or `media/`, never a mount), because GeoNames pins can't be re-downloaded (D-94). Join lane stacks to the shared, stateless `valhalla` network.
   - Prove it: two lanes running `./dev test-quick` at once, both green, and `./dev e2e` green in one lane, with the main dev stack and batch 33 untouched; record the host's peak RAM in the report.
   - Docs: a short "Parallel lanes" section in CLAUDE.md commands and docs/development (or the nearest existing dev doc).
   - Footprint: `dev`, `scripts` (stack.sh), `.githooks`, `compose.dev.yaml`, `.env.example`, docs (CLAUDE.md commands, dev doc). Flags: main-checkout.
   - Status: done (2026-11-23)

40c. **[X] Authentik sign-in and the account handover (PROPOSED: G-3, G-4, G-5).** Three dispatches (split 2026-11-23: the build runs in a lane; only the production steps need the main checkout).
   - **40c-1 [X]: build, in a lane.** Needs neither real data nor Adam's Authentik values. **Done (2026-11-24).**
     - **Authentik:** point production at Authentik per auth.md §7.2 (per-provider issuer, confidential client, `travel-users` group check, `auth_time`, end-session logout). D-57's back channel is dev-only.
     - **Tests:** Authentik-shaped claims (issuer with a trailing slash, `email_verified=false`, group lists, a missing group refused, `auth_time`); the `amr` second-factor check (G-5).
     - **Pre-exposure sign-in:** make it work over an SSH port-forward to `localhost:8784` (G-4), without weakening the public-host settings.
     - **`rebind_identity`:** owner role only, dry-run by default, one transaction, logged.
       - It moves the Authentik identity (issuer, sub, email, name) of a brand-new account that owns nothing onto the existing account, then deletes the empty account and both accounts' sessions.
       - It refuses in every other case, and never matches by email.
     - **`link_person <account> <person>`:** owner role, like `set_role`. It links a family member's new account to the person Adam already put on trips. This slice of T33's onboarding (auth.md §7.3) is pulled forward because trips default to `participants` visibility (§6.2): unlinked, family members can't see the trips they're on.
     - **Command tests:** RLS-level: rows untouched, sessions gone, every refusal.
     - Footprint: `accounts`, `core.web`, `config`, `compose.prod.yaml` and `.env.prod.example` (?), docs (auth.md, production.md). Flags: none (no migration expected (?)).
   - **40c-2 [H]: deploy and final copy, main checkout.** Needs Adam's Authentik app/provider and OIDC values in `.env.prod`.
     - Migrate dev to main's head and deploy the same commit to production (the copy needs identical migrations).
     - Prove discovery and JWKS work from inside the prod web container through the public hostname.
     - Run 40b's final copy after the orchestrator confirms Adam has stopped entering data in dev. Then end BLOCKED-ON-USER: Adam's first sign-in.
     - Footprint: the production stack, the main dev stack (real data), docs (production.md). Flags: main-checkout.
   - **40c-3 [H]: after Adam signs in, main checkout.**
     - Run `rebind_identity`, dry run first.
     - Adam signs in again and confirms he sees his history and trips; the counts are unchanged; his account is Admin.
     - Production now refuses `import-from-dev`.
     - Footprint: the production stack. Flags: main-checkout.
   - Status: done (2026-12-15): rebind 7→6 after a backup; set_role admin; import-from-dev refuses (code + test; not run). F-4's `amr` presence still to record (G-5's guard is live).
40d. **[M] Minimal go-live runbook and outside smoke test (the go-live slice of T38).**
   - **`docs/go-live.md`, for Adam:**
     - Authentik checks (§7.2 items 1, 2, 5: group binding, forced second factor, strict redirect URI; remove G-4's temporary URI);
     - adding a family member: Authentik user → `travel-users` → second factor at first sign-in → Member → `link_person`;
     - the tunnel routes: travel.* and trips.* to `localhost:8784`, and what happens to the ingest path rule;
     - the DNS records;
     - the scope flip;
     - rollback: delete the route, set the scope back to `tracker`;
     - what Cloudflare can see.
   - **Smoke:** generalize `scripts/tracker-smoke.sh` into a go-live smoke covering:
     - anonymous refusals on every private path;
     - headers and HSTS;
     - the trips → travel redirect;
     - ingest unchanged;
     - the Cloudflare robots.txt and 404 expectations noted 2026-11-19.
     - Include a local mode that runs the production image with scope `all` on an unpublished port, so 41a can test the exact go-live configuration before the "go". It builds the image from the current checkout and uses a throwaway DB, never production's, so 40d and 41a need no main checkout.
   - **Docs:** update phases.md 8.6 and docs/tracking/exposure.md for the production stack. The rest of T38 stays in item 40.
   - Footprint: `scripts` (smoke scripts), `dev`, docs (go-live.md, tracking/exposure.md, production.md). Flags: none.
   - Status: done (2026-11-24)
40e. **[H] Exposure, only after Adam's "go" and his tunnel change.**
   - Set production's scope to `all` (HSTS on) and redeploy.
   - Run the go-live smoke from outside the LAN.
   - Adam signs in at https://travel.adamcasada.com, and trips.* redirects.
   - Adam creates the first family account; it signs in as a Member and, linked, sees its trips.
   - Update PLAN.md, phases.md and the threat model's exposure row (D-73's tracker-only period ends).
   - Footprint: the production stack (`.env.prod` scope, redeploy), docs (threat-model.md). Flags: main-checkout.
    - Status: done (2026-12-15; live at https://travel.adamcasada.com; the localhost redirect URIs go after Adam's phone sign-in (pending))
40. **[S] The rest of T38:** the go-live checklist's SMTP, Turnstile, request-access and public-page parts, added to 40d's runbook. Re-tiered [M] → [S] 2026-12-14 (docs only).
    - Footprint: docs (go-live.md). Flags: none.
    - Status: done (2026-12-14; docs/go-live.md "0. Pre-exposure checks" and "Optional extras after go-live" A–D)
41a. **[R] Focused security review of the app as it will be exposed (read-only).**
   - **Anonymous surface** on travel.* and trips.* with scope `all` (via 40d's local mode):
     - the login wall (D-56, §7.6);
     - no public-renderer or other unexpected routes;
     - the redirect isn't open;
     - error pages without DEBUG.
   - **OIDC against Authentik:**
     - state, nonce and PKCE;
     - issuer and audience checks;
     - `(iss, sub)` keying;
     - group refusal;
     - session rotation and cookie flags;
     - logout and re-auth;
     - the second-factor check.
   - **What a signed-in Member can reach:**
     - IDOR spot checks on trips, legs, stops, persons, route versions, uploads, history tiles and the routing proxy;
     - the account directory (D-72, D-76);
     - deactivated accounts;
     - Admin limits.
   - **Uploads:** limits, quota, archive handling.
   - **Routing proxy:** abuse, the ORS key, rule 13.
   - **Production stack:**
     - settings enforced at startup;
     - ports `127.0.0.1` only, DB unpublished;
     - non-root, capabilities dropped;
     - secrets: `.env.prod` mode, not in images, logs or git; gitleaks, and try Betterleaks (Q-12);
     - dependency CVEs (pip, npm, base images);
     - the dev stack unreachable through the tunnel, and whether dev's :8780 was reachable via travel.* before 2026-11-17 (NEXT.md).
   - **Handover result:** no mock identities or synthetic accounts in production; raw checksums; `rebind_identity`, `link_person` and `import-from-dev` owner-only and refusing correctly; the backup encrypted and restorable.
   - **Out of scope, left for item 41:** public pages, request access, trip detection, merge, transfers, photos. None of these exist yet.
   - **Baseline:** main at 41a's start, including whatever Lane B merged by then (for example 14c's `trip_sheet` upload: defusedxml, size and archive limits). Backend merges wait from here until 40e's smoke passes.
   - **Output:** findings by severity. Blockers stop go-live.
   - Footprint: read-only (reviewer; doesn't count toward the lane limit); runs 40d's local mode. Flags: none.
   - Status: done (2026-11-24): 0 blockers, 6 fix soon, 11 minor (docs/review/2026-11-24-go-live.md); its delta-review checklist (12 steps) runs after 40c-3, before 40e.
   - **→ Pause:** 41a's findings summary, then ask for the exposure "go".
41. **[R] Full security and data-integrity review, read-only** (builds on 41a):
    - RLS, public routes, tokens, rate limits, headers, secrets, dependencies, leak tests;
    - the integrity of trip-detection locking (T20), the merge tool (T35), and transfers (T36).
    - Footprint: read-only (reviewer). Flags: none.
    - Status: done (2026-12-14; replaced by the delta reviews docs/review/2026-12-13-delta.md and 2026-12-14-delta-2.md on top of 41a)
    - **→ Pause:** the findings summary.
42b. **[H] Delta-review fixes, part 1** (added 2026-12-13 from docs/review/2026-12-13-delta.md): D-2 (flight re-import loses rule-7 flags after a transfer/join), M-1 (future-dated vehicle period skips the offer), M-2 (photo sweep vs merge race), M-3 (dev copy carries dev credentials), M-4 (lost-phone runbook), M-5 (invite form body limit), M-10 (push worker path check).
    - Footprint: `flights`, `vehicles`, `media`, `core` (devcopy, bodylimit), fe:pwa, docs. Flags: migrations (?).
    - Status: done (2026-12-13; D-400; vehicles 0004 applied in dev)
42c. **[H] Delta-review fixes, part 2** (after 44b, which shares `trips` and `core.policy`): D-1 (nightly map matching after a transfer publishes the new owner's raw history), M-6 (unused `transfer` RLS context exempts guard triggers), M-7 (map matching's Valhalla URL and proxies), M-8 (41a's F-13 wider), M-9 (purpose visibility ignores the candidate rule).
    - Footprint: `trips` (map matching, guards), `routing` (?), `core.policy`, `accounts` (F-13 answers) (?). Flags: migrations (?).
    - Status: done (2026-12-13; D-410; core 0004, core 0005, trips 0017 applied in dev)
42d. **[H] Public-sharing fixes from the second delta review** (added 2026-12-14 from docs/review/2026-12-14-delta-2.md; needed before Adam turns sharing on, not before go-live): S-1 (keyed trim converges on the zone edge), S-2 (pinless homes make no zone), S-3 (dirty trip with no job queued), N-1…N-7.
    - Footprint: `public`, `trips` (transfer reset, sharing API), fe:trips. Flags: migrations, api (?).
    - Status: done (2026-12-14; D-450; public 0004 applied in dev)
43a. **[M] Small fixes (frontend and tooling), beside 42a** (added 2026-11-24 from the NEXT.md fix list).
   - `./dev lane rm` deletes a merged branch even after the orchestrator rebased it (is-ancestor-of-main check instead of `git branch -d`), and removes the remote branch; lane builders get lane-specific scratch/log names.
   - The mobile list's search box keeps its text locally (21a's header-search fix), so fast typing doesn't drop letters.
   - The template's Instructions tab matches the UI's wording ("Import" / "Import trips from a spreadsheet"): rebuild docs/trips/trip-template.xlsx with its generator.
   - The basemap glyph 404 in the e2e: find the cause and fix it, or make the e2e ignore only that exact URL if it's an upstream gap (say which).
   - Footprint: `dev` (lane subcommand), `scripts/lane.sh`, fe:trips (mobile search only), docs/trips template, fe:map style/glyphs, e2e. Flags: none.
   - Status: done (2026-11-24; glyph 404 is an upstream OpenFreeMap gap, ignored for that exact URL)

43b. **[M] Go-live follow-ups from 42a** (added 2026-11-24).
   - When the hourly session re-check (D-108) answers 401 with its reason, the SPA goes straight to Authentik instead of showing its Sign in screen, so family members don't tap Sign in every hour; keep the screen for real sign-outs and refusals.
   - Lanes: `./dev build` in a lane must not retag shared images (`travel-history-backup:latest`): give lane builds a lane-specific tag.
   - Footprint: fe:api/auth handling (the 401 path, sign-in screen), `scripts/stack.sh` (image tags). Flags: none.
   - Status: done (2026-11-24; D-120, D-121)

43c. **[X] Don't lose a save to the hourly re-check** (added 2026-11-24 from 43b's report; D-108, D-120).
   - Today a write that arrives after the re-check is due gets 401, the SPA redirects and the form's input is lost. Let unsafe requests (POST/PUT/PATCH/DELETE) through during a grace window after the re-check falls due (for example up to 2× the interval), while safe requests trigger the re-check as now; past the window everything gets 401. Removing someone from travel-users still takes effect within the window; record the new bound in D-108's terms and go-live.md "Removing someone's access".
   - Tests: session and API tests for due, within grace and past grace, per method; the 43b redirect still fires on the next GET; the go-live smoke's F-3 check updated.
   - Footprint: `accounts` (sessions), fe:auth only if needed, scripts/golive-smoke.sh, docs. Flags: none.
   - Status: done (2026-11-24; D-122: writes get a grace equal to the interval, capped at 1 h; a refused read within the grace keeps the session, accepted by the orchestrator: same worst-case bound)

43d. **[M] Flaky TitleSearch "fast typing" test** (added 2026-11-24 from 21b's report: fails about 1 run in 3). Make it deterministic (fake timers or awaiting the debounced URL write), and check the hook (`trips/useFollowedText.ts`) has no real race behind it.
   - Footprint: fe:trips (TitleSearch test, useFollowedText). Flags: none.
   - Status: done (2026-11-24; a real race in useFollowedText, fixed with an echo queue; 30/30 isolated runs green)

43e. **[H] Forms hold the re-check redirect while they have unsaved input** (added 2026-11-24 from 43c's report). A read during an edit after the check fell due (a refetch on tab focus, a place search while typing) still redirects and loses the form; the server already keeps the session for the save (D-122). Forms with unsaved input defer the redirect (or keep the draft in sessionStorage and restore it after sign-in). Runs after 21b merges (it changes many of those forms).
   - Footprint: fe:auth (recheck), fe:trips forms, fe:routing editor (unsaved line). Flags: none.
   - Status: done (2026-12-06; D-131: the redirect is held while any editor has unsaved input; no browser storage)
43f. **[M] Flaky frontend and e2e waits** (added 2026-12-06): `MobileShell.test.tsx` "the Me page holds the account menu" failed once under load (after switching to the desktop layout, `findByRole("link", {name: "Review"})` found an empty body; passes on rerun); the e2e's raw-history map wait failed once (14a-2's lane). Make both deterministic (await the lazy shell, a longer or event-based wait), and check for a real race.
   - Footprint: fe:shells (test), e2e. Flags: none.
   - Status: done (2026-12-07; D-260; lane e2e Chrome runs on the stack network)
43g. **[H] Apply the sheet version to a flagged confirmed trip** (added 2026-12-07; pulled forward because Adam is about to enter many historical trips by spreadsheet). A re-imported trip sheet that changed a confirmed trip only flags it (rule 7, D-101/D-102); the review flag needs an explicit "apply the sheet version" action (per field or whole trip, with a diff, never silent), audited; in-app edits since the import still win unless the user picks the sheet's value. Runs after 24 (both change `trips`).
   - Footprint: `trips` (services, review flags), `history` (trip-sheet parsed tabs, read), fe:review (flag panel), fe:imports (?). Flags: api.
   - Status: done (2026-12-07; D-280; owner-only apply from /review flags)

43i. **[S] Small follow-ups** (added 2026-12-14): push for transfer offers through 37's `webpush` seam (NEXT-37); `policy.can_import_with_token` wrapper (NEXT-44c).
    - Footprint: `accounts` (notify), `trips` (the transfer-offer notification hook only), `core.policy` (import section). Flags: none.
    - Status: done (2026-12-14; no new decision: the push already flowed through `notify_user`, now tested)
43j. **[S] Flaky rate-limit test** (added 2026-12-14): `tests/test_production.py::test_public_pages_are_limited_per_address` failed once in the end-of-run full suite (200, not 429) and passed 3/3 alone: its three requests can straddle the limiter's epoch-aligned fixed window under load. Pin the window in the test (pass `now` or patch the clock), same for the CF-Connecting-IP test beside it.
    - Footprint: tests only. Flags: none.
    - Status: done (2026-12-15)
43k. **[S] Restore test: report missing raw files instead of crashing** (added 2026-12-15): `backup/verify_raw.py` stops at the first `history_rawfile` row whose encrypted file is absent (dev's two synthetic rows lost with the HDD), so dev's `./dev restore-test` never checks the rest. Report each as MISSING, verify the others, exit non-zero; say in docs/backups.md that dev's two lost rows are expected.
    - Footprint: backup/, docs. Flags: none.
    - Status: done (2026-12-15)
43l. **[S] Static assets: compressed and cached** (added 2026-12-15): production serves the SPA's hashed assets uncompressed (`main-*.js` 735 KB raw, ~200 KB gzipped; ~2.5 MB first load) with `Cache-Control: max-age=60`, so every visit refetches them (painful on a slow phone link). Pre-compress (gzip + brotli) at image build so WhiteNoise serves them, mark hashed `/app/assets/*` immutable (long max-age), keep `index.html`, `sw.js` and the manifest revalidated; a test per header; check the CSP/headers smoke still passes.
   - Footprint: `config` (WhiteNoise settings), the Dockerfile, fe:pwa (build). Flags: none.
   - Status: building (2026-12-15, lane 2, with 43j and 43k)
43h. **[M] Trip-sheet and e2e fixes** (added 2026-12-12 from NEXT's fix list; after 34, which shares `trips`): the sheet parser's false "arrives after leaving" warning on a round trip whose last leg returns to the first stop; e2e leaves a done trip-sheet batch, person "E2E Sheet Cousin" and tag "e2e" behind (extend `e2e_cleanup`); the go-live smoke test's expectations for Cloudflare's robots.txt and 404s.
    - Footprint: `trips` (sheet parser), `history` (e2e_cleanup), scripts (smoke). Flags: none.
    - Status: done (2026-12-13; D-340)
42a. **[X] Go-live hardening from 41a** (re-scoped 2026-11-24: 41a found no blockers, but these are cheap and should land before 40c-2 deploys; docs/review/2026-11-24-go-live.md).
   - F-1 CSP for the installed PWA (WhiteNoise serves before the CSP middleware); F-2 no 40 MB anonymous bodies (per-endpoint limits); F-3 removing travel-users ends sessions at next request or refresh, plus an owner-role deactivate command; F-6 refresh pinned base digests and re-run the CPU smoke test (no AVX); F-7 Ninja docs/schema off in production, `requests` errors in `OidcBearer` → no user; F-8 tunnel requests with a non-public Host → 404; F-9 scope `all` requires an https issuer and client credentials; F-10 `public` visibility refused (422) until T37; F-11 dev-copy pruning and `e2e_cleanup` cover e2e persons, the `e2e` tag and trip-sheet batches. Smoke checks for each where possible.
   - F-4 is checked in 40c-2 against the real token; F-5 is recorded in docs (40e); F-12 onward go to item 43.
   - Footprint: `core.web` (exposure, loginwall, CSP), `config`, `accounts` (oidc, provisioning, deactivate), `core` (devcopy), `trips` (visibility validation), Dockerfiles/compose pins, `scripts` (smoke). Flags: none expected (no migration; the API change is validation only).
   - Status: done (2026-11-24; D-107–D-111)
42. **[H] Blocker fixes.**
    - Footprint: from item 41's findings. Flags: set when dispatched.
    - Status: done (2026-12-14; no blockers found; the fixes went in 42b, 42c and 42d)
43. **[M] Other fixes.**
    - Footprint: from item 41's findings. Flags: set when dispatched.
    - Status: done (2026-12-14; folded into 42b, 42c and 42d)
44. **[H] T39 session 1:** Android architecture plus a patterns doc.
    - Footprint: `android` (new top-level dir), docs/design (patterns doc). Flags: none. Can run beside items 33–39 once 32b is done.
    - Status: done (2026-12-12; D-310; `./dev android build|test`, debug APK from an empty cache; release key is Adam's step)
    - **44b [H] Companion token scopes (NEXT-44 B1 + B2, added 2026-12-12):** `trips_read` scope with `GET /api/v1/companion/trips` (id, title, dates; trips the account may add photos to; capped) and `GET /api/v1/companion/session`; API + RLS tests, §6.3 matrix, companion-upload.md. Before 45's trip picker.
      - Footprint: `accounts` (tokens), `trips` (companion list, read only), `core.policy` (?), docs. Flags: api, migrations.
      - Status: done (2026-12-13; D-390; accounts 0009, trips 0016 applied in dev)
    - **44c [H] Companion `imports` scope (NEXT-44 B3, added 2026-12-12):** Timeline uploads from the phone; RLS openings for the import tables in a new migration.
      - Footprint: `accounts` (tokens), `history` (imports). Flags: api, migrations.
      - Status: done (2026-12-14; D-430; accounts 0010, history 0017 applied in dev; opt-in per phone at pairing)
45. **[M] The rest of T39.**
    - Footprint: `android`. Flags: none.
    - Status: done (2026-12-13; D-350; share target, uploader, upload list; real-device check is Adam's, docs/android.md)
46. **[M] Optional, in order:** split 2026-11-23 into one item per task so each can pair.
    - **46a [M] T16:** the other flight importers. Split 2026-12-13 (usage): **46a-1** MyFlightRadar24 + Flighty (done 2026-12-13, D-380; formats medium-confidence until checked against a real export); the rest (App in the Air, TripIt ICS, JetLog, byAir) only once Adam says he used them.
      - Footprint: `flights`, `history` (import kinds). Flags: migrations (?), api (?).
      - Status: todo
    - **46b [M] T41:** the Tauri desktop wrapper.
      - Footprint: `desktop` (new top-level dir), fe:platform. Flags: none.
      - Status: done (2026-12-14; D-470; `./dev desktop build|test`, Linux .deb; Windows/macOS documented; real-desktop check is Adam's, docs/desktop.md)
    - **46c [M] T42:** a regional PMTiles basemap. Check its storage against resource-budget.md first; ask Adam if it would exceed the budget.
      - Footprint: fe:map (basemap), compose files (tile serving) (?), docs. Flags: none.
      - Status: done (2026-12-14; D-480; off until Adam enables it; Kansas + world z6 = 310 MB; lower 48 z14 8.9 GB or larger needs his OK, ideally after the Ryzen move; docs/basemap.md)
    - **46d [M] T45:** backend type checking (mypy + django-stubs).
      - Footprint: every backend app and `config`, `dev` (lint). Flags: none. It overlaps every backend item, so it pairs only with frontend-only or Android items.
      - Status: done (2026-12-14; D-460; `./dev typecheck`, also in `./dev lint`; 12 modules on a documented ignore list to narrow over time)

**Later, only when I ask:**
- T40 Immich [X, then H].
- T43 bake-off conclusion [H], after 4–6 weeks of tracking data.
- T44 North America Valhalla build [H], after the Ryzen migration and with my approval.

## Task reference (from the 2026-10-21 audit)

Reference only: the work order above sets order, tiers and status. Folded in from the audit's STATUS.md on 2026-11-10 (Stage 0); PLAN §N references now resolve through the section map in PLAN.md.

### Tasks

Nature: mech = mechanical, mod = moderate, hard. Size is S/M/L/XL with approximate files and lines. "Conf" = confidence it fits one focused session.

| ID | Task (phase) | Size | Nature | Risk if wrong | Ambiguity | Depends on | Conf |
|---|---|---|---|---|---|---|---|
| T1 | Write `docs/timeline-export.md`; fix PLAN/CLAUDE drift (#3, #10–12) | S (3 files, ~120) | mech | low | settled | — | high |
| T2 | PostgreSQL rate limiter (`travel/core/ratelimit.py`) + tests (#2) | M (3 files, ~200) | mod | medium (abuse of public endpoints) | settled (D-10) | — | high |
| T3 | Raise Vite memory limit; e2e cleanup; hide or wire the search box (#5, #8, #9) | S (3 files, ~40) | mech | low | settled | — | high |
| T4 | Decide account-row visibility; restrict via a view or column grants (#6) | S–M (2 files, ~120) | hard (RLS) | medium (privacy) | **needs decision** | Adam (or accept a proposed default) | high |
| T5 | Realistic-size import test (500 MB–1 GB synthetic: time, RSS, DB size) (#4) | M (1 script, ~150) | mod | high if skipped (real import OOM or timeouts) | settled | — | high |
| T6 | 2.3 Raw-history map: points MVT (RLS, grid aggregation), segments overlay, date filter, coverage strip | M–L (~8 files, ~700) | mod | medium (privacy; RLS backs it) | settled (§14) | — | medium |
| T7 | 2.4 Tracker ingestion: OwnTracks/Overland endpoints, device tokens UI, QR/deep links (OwnTracks, Overland, Colota, GPSLogger), `docs/tracking/` | L (~12 files, ~1200) | hard | high (public write endpoints, tokens) | settled (§9) | T2 | medium |
| T8 | Design + implement cross-user periodic jobs under RLS (user enumerator function / per-user scheduling) | S–M (~3 files, ~150) | hard | medium | **not designed in PLAN** | — | high |
| T9 | 2.5 Home periods: night-location algorithm, suggestions, review UI, manual entry (map pin), gap/overlap validation | L (~10 files, ~1200) | hard | medium-high (feeds detection and privacy zones) | mostly settled (thresholds) | T6; address search needs T26 | low–medium (likely 2 sessions) |
| T10 | 2.6 Daily coverage job + bake-off page | M (~6 files, ~500) | mod | low | trip-comparison part needs 4.2 | T7, T8, (T20) | medium |
| T11 | Wipe synthetic dev data before the first real import (D-67) | S | mech | high (must touch dev data only) | settled | Adam's export | high |
| T12 | 3.1 OurAirports/OpenFlights loaders, `DatasetVersion`, attribution page | M (~5 files, ~400) | mod | low | settled | — | high |
| T13 | 3.2 Flight template, spreadsheet conversion script, date-aware code resolution, unmatched report | L (~6 files, ~800) | mod | medium (wrong airports) | mostly settled | T12; Adam's spreadsheet (synthetic first) | medium |
| T14 | 3.3 Great-circle arcs (antimeridian), flights on the map, trip grouping (trip key or auto-group candidates) | M–L (~6 files, ~600) | mod | medium | settled | T13 | medium |
| T15 | 3.4 Dedupe flights vs Timeline FLYING segments | S–M (~2 files, ~200) | mod | medium | settled | T13 | high |
| T16 | 3.5 Six other flight importers (MFR24, Flighty, App in the Air, TripIt, JetLog, byAir) | L (~8 files, ~900) | mod | low | formats medium-confidence | T13 | low (2 sessions) |
| T17 | 4.1 Valhalla compose project, Kansas tiles, backend client, `trace_route` wrapper | M (~5 files, ~400) | mod | low-medium (resources) | settled | — | high |
| T18 | 4.3a Trips/legs/participants/tags/stops API using `policy` + API-level permission tests | L–XL (~10 files, ~1500) | hard | high (permission leaks) | settled (§6, §17) | — | low (2 sessions) |
| T19 | 4.3b Desktop catalog UI: map home (trip MVT from `route_simplified`), list+map, filters, bulk edit, tags, participants, shortcuts | XL (~15 files, ~2000) | hard (UI) | medium | settled (§18) | T18 | low (2–3 sessions) |
| T20 | 4.2 Trip auto-detection (overnight, day trips, stay points, modes, legs, flight matching, fingerprints) + keyboard review queue | XL (~12 files, ~2000) | hard | high (data integrity, locked trips) | mostly settled; tune with real data | T9, T18, T13, (T17) | low (2–3 sessions) |
| T21 | 4.4 Vehicles: CRUD, ownership-history UI, "is it this one?" (SECURITY DEFINER plate match), merge, rental quick-add | L (~8 files, ~1000) | hard | medium (merge integrity, private fields) | settled | T18 | medium |
| T22 | 4.5 Map matching of drive legs (chunk, stitch, frozen route versions, simplified copies) | M (~4 files, ~400) | mod | medium | settled | T17, T20 | medium |
| T23 | 5.1 Routing proxy (Valhalla→ORS→FOSSGIS, OSRM normalization, throttle, cache, provenance) | M–L (~6 files, ~600) | mod | medium (ToS, personal data) | Q-9 open | T17, T2; ORS key (Adam) | medium |
| T24 | 5.2 Manual trip creation with proposed route | M (~5 files, ~500) | mod | low | settled | T23, T19 | medium |
| T25 | 5.3 Drag-to-reshape editor (gpx.studio MIT port, zoom anchors, undo/redo, save as new version) | XL (~8 files, ~1800) | hard (UI) | medium-high (rework) | settled (§13.4) | T23, T19 | low (2–3 sessions) |
| T26 | 6.1 Natural Earth, Census, GeoNames loaders + offline reverse geocoding | M (~5 files, ~500) | mod | low | settled | — | high |
| T27 | 6.2 Territories visited (through vs stopped-in; airports only for flights; cache + rebuild) | L (~6 files, ~800) | hard (geometry performance) | medium | settled | T26, T18, routes | medium |
| T28 | 6.3 Distances by vehicle/mode/year, flight stats, stats pages | M (~6 files, ~700) | mod | low | settled | T27, T21 | medium |
| T29 | 7.1 Mobile shell features (browse, filter, edit tags/participants/notes/contributions) | M–L (~8 files, ~800) | mod | medium | settled | T18, T19 | medium |
| T30 | 7.2 PWA polish (install, offline shell, iOS meta) | S–M (~4 files, ~200) | mech | low | Q-8 (HTTPS for testing) | Adam for HTTPS test path | high |
| T31 | 7.3 Basic photos: upload, Pillow re-encode, GPS/EXIF strip tests, thumbnails, limits, cover, protected serving, orphan sweep | L (~10 files, ~1000) | mod | high (GPS leak) | settled (§16.1) | T18 | medium |
| T32 | 7.4 Companion upload API docs + bearer photo upload | S–M (~3 files, ~200) | mod | medium | settled | T31 | high |
| T33 | 8.1 Request access: landing, form, Turnstile, rate limits, Web Push (VAPID), email, re-auth approve, provisioner stub, invites/QR, allowlist, onboarding | XL (~18 files, ~2000) | hard | high (abuse, account takeover) | mostly settled (§7.3–7.5) | T2; real keys later (Adam) | low (2–3 sessions) |
| T34 | 8.2 Roles + contributions UI (notes, photos, own legs, own tags, consent, own-leg participation) | L (~10 files, ~1200) | hard | high (permissions) | settled | T18, T19, T31 | medium |
| T35 | 8.3 Duplicate check / join / merge tool | L (~6 files, ~800) | hard | high (data integrity) | outline settled | T18, T34 | medium |
| T36 | 8.4 Transfers (bulk offers, SECURITY DEFINER accept, vehicles) | M–L (~6 files, ~700) | hard | high (ownership) | settled | T21, T34 | medium |
| T37 | 8.5 Public trips/profiles: snapshot builder, `travel_public` renderer, privacy-zone clipping, consent, noindex, rate limits, sentinel leak tests | XL (~14 files, ~1800) | hard | **high (privacy leak)** | settled (§6.5) | T2, T9, T18, T31 | low (2 sessions) |
| T38 | 8.6 Go-live checklist doc | S (1 file, ~150) | mech (careful) | medium | settled | T33, T37 | high |
| T39 | 9 Android companion (Kotlin, AppAuth, UIDT/WorkManager resumable uploader, share target, trip picker, Docker build, signing) | XL (new project, ~3000) | hard | medium | settled (§19.1) | T32; Authentik for real use | low (3+ sessions) |
| T40 | 10 Immich integration (encrypted per-user keys, SSRF rules, suggestions, thumbnail proxy, stripped public copies) | L–XL (~10 files, ~1200) | hard | high (credentials, SSRF) | settled (§16.2) | Adam's Immich | medium |
| T41 | 10 Tauri desktop wrapper | M | mod | low | settled | T19 | medium |
| T42 | 10 Regional PMTiles basemap | M | mod | low | needs OK on storage | — | medium |
| T43 | 10 Bake-off conclusion | S | analysis | low | — | 4–6 weeks of T7/T10 data | high |
| T44 | Full North America Valhalla build | M (ops) | mod | high (resources) | Q-4 | Adam approval; Ryzen or VM | medium |
| T45 | Optional: backend type checking (mypy + django-stubs) (#13) | M | mech | low | — | — | medium |
| T46 | Optional: faster tests (module-scoped scenario fixture; mark the memory test slow) | S–M | mod | low | — | — | high |

### Audit findings

| # | Finding | Paths | Severity |
|---|---|---|---|
| 1 | **Migration history rewritten after commit.** All initial migrations were regenerated in 57e9a01 (DB-level `on_delete`), and the RLS migration was edited in 8ea6efa. A DB built at an earlier commit can't migrate forward. The dev DB was reset, so the current state is consistent. | `backend/travel/*/migrations/0001_initial.py`, `core/migrations/0002_row_level_security.py` | cosmetic now; blocker if it ever happens after real data. Add a "never edit applied migrations" rule |
| 2 | **Rate limiter missing.** It is planned in D-10, §9.1 and §20, but `travel/core/ratelimit.py` doesn't exist and the `RateLimitBucket` model is unused. CLAUDE.md lists `ratelimit` as part of core. Needed before ingestion (2.4) and public routes (phase 8). | `backend/travel/core/`, `CLAUDE.md` | fix soon |
| 3 | **Broken doc link.** The phase-0 checklist links `docs/timeline-export.md`, which doesn't exist; the export steps are only in the History page. Also referenced but not yet built (future phases): `docs/tracking/`, `docs/flights/template.csv`, `data/fixtures/flights_synthetic.csv`. | `PLAN.md` §23 | fix soon (S) |
| 4 | **2.2 acceptance criterion loosened.** It required "a 1 GB synthetic file stays under the worker limit". The test instead compares ~3.5 MB and ~14 MB files and checks that peak memory stays flat. No realistic-size import (hundreds of MB) has been run, so real-scale time and memory are UNVERIFIED. | `backend/tests/test_timeline_import.py`, `PLAN.md` §23 | fix soon (before the first real import) |
| 5 | **Vite dev container at 82% of its memory limit.** Risk of an OOM kill. | `compose.dev.yaml` | fix soon (S) |
| 6 | **Every account row is readable by the whole family.** The `accounts_user` SELECT policy lets every family member read every user row, including email and OIDC subject, at the DB level. The API exposes only `/me` today. PLAN doesn't decide this. | `core/migrations/0002_row_level_security.py` | fix soon (decide before 8.2 lists users) |
| 7 | **Policy layer is ahead of the API.** 20 of 24 functions in `travel/core/policy.py` have no caller outside tests, because no trip, vehicle or home endpoints exist yet. Same for `has_recent_auth` and the frontend notifications adapter and `canWatchFolders`. This is planned code, not dead code, and nothing tests it at the API level. | `travel/core/policy.py`, `frontend/src/platform/*` | cosmetic (track) |
| 8 | **e2e leaves data behind.** Each smoke-test run leaves a duplicate import batch in the dev DB (8 so far). | `e2e/smoke.mjs` | cosmetic |
| 9 | **Desktop search box does nothing.** It has no handler. | `frontend/src/shells/DesktopShell.tsx` | cosmetic |
| 10 | **Mobile tabs drift from the plan.** The tab bar is Map/Trips/History; PLAN §18.3 says Map/Trips/Add/Me. | `frontend/src/shells/MobileShell.tsx` | cosmetic (PLAN drift) |
| 11 | **D-23 wording is wrong.** It says tests use `SET LOCAL ROLE`; the code uses `SET ROLE` with `RESET ROLE` on teardown. | `PLAN.md` §24, `backend/tests/conftest.py` | cosmetic |
| 12 | **Image tags aren't fully pinned.** CLAUDE.md says they are, but `python:3.13-slim-trixie`, `node:24-trixie-slim` and `postgis/postgis:18-3.6` are moving tags without digests. | `compose*.yaml`, Dockerfiles | cosmetic |
| 13 | **No backend type checking.** The conventions call for type hints, but nothing checks them. | `backend/` | cosmetic |
| 14 | **Duplicated or abandoned code: none found.** Each concern has one implementation. The resume-notes file and a stray file were removed before the first commit. | — | — |
| 15 | **Broken commits:** HEAD is verified green. Intermediate commits weren't re-tested (UNVERIFIED); each milestone message claims a green run. See #1 for migration incompatibility between commits. | — | cosmetic |
| 16 | **Permission tests that don't exist yet.** The matrix (45 actions × 7 actors) covers the RLS and policy layers, and the upload, import and preferences endpoints have API-level tests. Missing, because the features don't exist: API-level tests for trips, legs, vehicles and homes; public-page leak tests; ingestion-token tests. | — | track (each must land with its feature) |

## Changelog
- 2026-12-15: item 48 done and verified in lane 2, merged (`./dev build`, lint clean, `./dev test-quick` 5336 + 561 passed in the main checkout). D-520: NA Valhalla built and served on Adam's desktop (`./dev valhalla desktop go`), coverage `north-america`, 3 s connect timeout + 60 s skip, `route_legs` (dry run by default). Production switch waits for the desktop's smoke (NEXT-48.md); then copy BUILD_INFO numbers into resource-budget §21.2 and run routing.md §13.5's 20-route comparison. Vehicles, nicknames and Grandad created in production; the family-trips import is with Adam.
- 2026-12-15: item 47 done and verified in lane 1, merged (accounts 0012, trips 0018; `./dev build`, lint clean, `./dev test-quick` 5289 + 561 passed in the main checkout). D-500 (Admin's direct owner change; nicknames). Bigger trip-sheet gaps (travellers per stop, a campground kind, approximate stop/leg times) left in NEXT-47.md for Adam's call. Family-trips workbook rebuilt for the new format (private).
- 2026-12-15: Adam approved North America routing on his Windows desktop (32 GB, 780 GB SSD) served to production over the home LAN (firewall: only the server), until the Ryzen move. Item 48 [H] dispatched in lane 2 (desktop build steps first, NA coverage, production switch, a one-time route-the-imported-trips command). Item 47 resumed after a usage-limit stop.
- 2026-12-15: 43j, 43k, 43l done and verified in lane 2, merged (`./dev build`, `./dev lint` clean, `./dev test-quick` 5177 + 552 passed in the main checkout; the builder's golive-smoke local PASS). D-510. First load 2.59 MB raw → 0.58 MB brotli; hashed assets immutable. Adam's infra agent added Authentik's admin-only recovery flow; go-live.md's invite step updated.
- 2026-12-15: **Go-live (40e).** Pre-exposure checks on main: full-history gitleaks clean (658 commits), `./dev test` 5205 + 552 passed, `golive-smoke local` PASS (two over-strict checks fixed in the script: Cloudflare's managed robots.txt by body, public pages' no-referrer). Adam's "go", his tunnel edit (travel.* and trips.* → 8784, no path). `TRAVEL_PUBLIC_SCOPE=all`, `./dev prod smoke` and `golive-smoke https://travel.adamcasada.com` PASS (61 checks). Pending: Adam's phone sign-in, then his infra agent removes the localhost redirect URIs. 40c-3 done the same day. 28 persons added in production for Adam's family. Item 47 (nicknames, Admin owner change) dispatched in lane 1; 47b (the family trips import) follows.
- 2026-11-10: item 1 done and verified (commits pushed, tree clean, `./dev test-quick` 432 + 18 passed; builder-medium confirmed running Opus 5.5 at medium effort).
- 2026-11-11: item 2 done and verified (pushed, tree clean, `./dev test-quick` 512 + 18 passed; builder-xhigh confirmed running Opus 5.5 at xhigh).
- 2026-11-11: item 3 blocked because the /bulk HDD is failing (read-only, I/O errors); item 4 deferred. Skipping ahead to item 5, which doesn't write to /bulk.
- 2026-11-11: item 5 done and verified (pushed, tree clean, `./dev test-quick` 601 + 26 passed; builder-high confirmed at high; RLS migration 0007 checked: same conditions, evaluated once per statement). Added fix item 5a for low-zoom scaling, segment tile key and the e2e upload check, gated on item 3's measurements.
- 2026-11-11: item 6 done and verified (pushed, tree clean, `./dev test-quick` 1072 + 26 passed; builder-xhigh at xhigh). Item 13 now lists item 6's leftovers, including aligning note/track rules for removed participants. D-81 and Q-16 are waiting for Adam.
- 2026-11-16: item 7 done and verified (pushed, tree clean, `./dev test-quick` 1245 + 31 passed; builder-xhigh at xhigh). It was interrupted by the usage limit and resumed. D-82 and Q-17 are waiting for Adam.
- 2026-11-17: Adam approved D-81, D-82, D-83 (item 5 tiles), the D-76 directory fields, Q-10, Q-12, Q-16 and Q-17. Item 3 is unblocked by D-84 (bulk on the SSD while the HDD is replaced). Item 8 is dispatched to prepare only.
- 2026-11-17: item 8 prepared and verified (pushed, tree clean, `./dev test-quick` 1260 + 31 passed; the ingest service on 127.0.0.1:8783 returns 404 off the ingest paths and sends HSTS and security headers). Waiting for Adam's "go". Item 3 dispatched meanwhile.
- 2026-11-17: item 3 done and verified (`./dev test-quick` 1260 + 31 passed). The builder lost Bash access at its last step, so the orchestrator committed its docs. Finding #4 is closed. The tiles confirm item 5a is needed: whole-history point tiles take 1–2 s at 3.6 M points. Point storage is about 347 B per point, so 20 M points would be about 7 GB against a 5 GB budget; the budget note is in resource-budget.md §21.1. Item 5a dispatched.
- 2026-11-18: item 5a done and verified (`./dev test-quick` 1375 + 31 passed, now about 3.3 min). Whole-history tiles take 50–274 ms; the cost is +37 % import time and +36 % point storage (about 9.3 GB at 20 M points). D-86 is waiting for Adam. Item 8 still waits for "go", so item 9 was dispatched.
- 2026-11-18: item 9 done and verified (`./dev test-quick` 1394 + 31 passed). D-87 (the per-user job runner) is waiting for Adam. Item 10 dispatched with synthetic flights.
- 2026-11-18: reordered at Adam's request: items 13, 20 and 21 run right after item 10, so he can add and browse trips sooner. T19 depends only on T18, so no dependency is broken. Item 4 jumps the queue when its prerequisites arrive.
- 2026-11-18: Adam approved item 8 ("go"). Its last step runs right after item 10.
- 2026-11-19: item 10 done and verified (`./dev test-quick` 1523 + 32 passed; the dev stack was restarted to pick up new packages). D-88 is waiting for Adam. The tunnel route isn't in place yet (travel.adamcasada.com answers 404 from Cloudflare), so item 8's last step waits for Adam's dashboard change and item 13 runs now.
- 2026-11-19: tunnel route live (Adam). The outside smoke test passed except two Cloudflare-side items: its managed /robots.txt answers 200, and Cloudflare's own 404s carry no app headers because the path rule never forwards those paths. Fix the smoke script's expectations in a later fix item. At Adam's request, added trips.adamcasada.com as a second public host (`.env` TRAVEL_PUBLIC_HOSTS; ingest recreated; it answers like travel.*). Adam adds its tunnel route. TRACKER_BASE_URL stays travel.*. Before go-live (T38), pick one canonical host for the web app (Authentik redirect URIs, one login) and redirect the other.
- Item 4 note: the synthetic-data wipe must keep the phone's tracker points and tokens (stored under dev-admin until Authentik is live).
- 2026-11-19: item 13 done and verified (`./dev test-quick` 2044 + 32 passed; matrix 665 cases). D-89 is waiting for Adam. Reordered at Adam's request so manual trips with road routes come sooner: 20 → 21 → 17 → 25 → 26. Tracking is on hold and the ingest service is stopped.
- 2026-11-19: item 20 done and verified (`./dev test-quick` 2117 + 72 passed; e2e covers creating, editing and deleting a trip). Adam can now enter trips, stops, legs and people. D-90 is waiting for Adam. Moved item 21 after 26, because item 20 already covers manual entry and Adam's priority is road-routed legs. Item 17 dispatched.
- 2026-11-19: item 17 done and verified (Valhalla 3.9.1 healthy, the orchestrator's smoke test passed, `./dev test-quick` 2125 + 72 passed). D-91 is waiting for Adam. Item 25 dispatched; there's no ORS key yet, so the ORS path is built and tested against mocks and goes live when `ORS_API_KEY` appears.
- 2026-11-18: item 25 done and verified after resuming from the usage-limit checkpoint (pushed, tree clean, `./dev test-quick` 2199 + 78 passed; e2e routes and saves a Kansas leg through Valhalla). ORS is built and mock-tested and goes live when `ORS_API_KEY` is set and web/worker restart. D-92 was recorded by the builder; it waits for Adam like D-89–91. Item 26 dispatched.
- 2026-11-18: Adam added ORS_API_KEY to .env. Web/worker recreated after Adam's import finished; a Denver→Boulder test route came back from ORS (46 km). ORS is live.
- 2026-11-18: Adam asked to move Authentik/go-live up so he and his family can start adding trips. After item 26 reports, dispatch the planner to plan a minimal family go-live slice next (prod web service, real Authentik OIDC, hardening §7.7, focused security review, exposure on Adam's "go"). Adam's answers (defaults): public at travel.adamcasada.com behind Authentik 2FA (exposure still needs his explicit "go" and his tunnel change); he creates family accounts in Authentik and they become Members, request-access form stays later; a focused security review of the exposed app before go-live; item 26 finishes first.
- 2026-11-18: Adam started a real Google Timeline import through the app on the dev stack. Don't interrupt it: no restarts of web/worker/db until it finishes (this delays the ORS restart). The dev DB now holds real data, so item 4's "wipe synthetic data" step must be re-planned (no blanket wipe), and backups of real data need AGE_RECIPIENT. Builder of item 26 told to leave the stack alone.
- 2026-11-18: Adam prioritized item 14 (T26 places: GeoNames gazetteer, so stops can be entered by city name) to run right after item 26, then the family go-live slice. Don't interrupt item 26. The go-live plan must include moving dev-admin's data (imported history, trips, tracker points) to Adam's real Authentik account at his first sign-in. Order: 26 → planner (place 14 next, then go-live slice) → 14 → go-live items.
- 2026-11-18: item 26 done and verified (pushed, `./dev test-quick` 2224 + 103 passed; e2e drags an anchor and saves a hand-edited version). Adam's real import (batch 33, 193,009 points) checked intact afterwards. D-93 (saving edited routes) waits for Adam with D-89–92. Planner dispatched for the item 14 + family go-live re-plan.
- 2026-11-18 (planner): new execution order: 14 → 40a–40d → 41a → 42a → pause (findings + "go") → 40e → 4 → 21 → 27 → pause B → 11 → 12 → pause A → 15 … Reason: Adam's 2026-11-18 priorities (city search, then family go-live), with dependencies kept.
- 2026-11-18 (planner): split T26. Item 14 is now the GeoNames gazetteer and finding a stop by city name, which is Adam's ask. New 14a (Natural Earth, Census, reverse geocoding) runs before item 28, its only dependant.
- 2026-11-18 (planner): added 40a [X], a production stack separate from dev (PROPOSED: G-1). Reason: dev's DB takes WIP migrations, test DBs, e2e writes and restarts, and its dev web is DEBUG runserver with a mock login, so family data can't live there.
- 2026-11-18 (planner): added 40b [X], the data move into production (dump and restore of dev, then pruning the copy). Reason: the real import already happened in dev (batch 33), so a dump and restore keeps it and the hand-entered trips without new export code.
- 2026-11-18 (planner): re-planned item 4 [M → H] as removing the dev copy of the real data (PROPOSED: G-6). Reason: there's nothing left to import, a blanket wipe would destroy real data, and deleting real data needs Adam's approval.
- 2026-11-18 (planner): added 40c [X, then H], the Authentik sign-in and identity handover (PROPOSED: G-3–G-5). Reason: the OIDC client was tested only against the mock, and append-only points and raw files (D-49) rule out moving rows to a new account.
- 2026-11-18 (planner): pulled T33's account-to-person link forward into 40c as an owner-role command. Reason: trips default to `participants` visibility, so unlinked family members wouldn't see the trips they're on.
- 2026-11-18 (planner): added 40d [M], the minimal go-live runbook and smoke test (T38's go-live slice, plus the Cloudflare smoke fix from 2026-11-19); item 40 keeps the rest of T38. Reason: Adam needs a checklist for the tunnel change and adding family accounts now; SMTP, Turnstile and public pages come later.
- 2026-11-18 (planner): added 41a [R], a focused review of the exposed surface before go-live, and 42a [H] for its blockers; item 41 stays the full final review. Reason: Adam asked for a focused review before exposure.
- 2026-11-18 (planner): added 40e [H], the exposure after Adam's "go". Reason: exposure is a stop-and-ask step and needs his tunnel change.
- 2026-11-18 (planner): items 36–39 and the §6.5 snapshot allowlist stay after go-live. Reason: request access stays later (Adam), and no public renderer routes exist, so 41a only has to confirm the anonymous surface.
- 2026-11-18 (planner): moved item 27 (editor polish, scope from item 26's report) before Review pause B. Reason: pause B reviews the desktop catalog, which includes the route editor.
- 2026-11-18 (planner): batched questions G-1 to G-6 for Adam at the top of the work order, all PROPOSED with recommended defaults. Reason: the prod stack, the backup gate, the handover, the pre-exposure sign-in, the 2FA check and deleting the dev copy each need his approval.
- 2026-11-18: Adam requested a spreadsheet trip import (stops block, then a legs block found by its own header row, legs referencing stops by row number; template xlsx). Design-only agent (builder-high) dispatched in a separate worktree on branch design/trip-spreadsheet, in parallel with item 14, at Adam's explicit request (a one-off exception to sequential dispatch; it never touches the dev stack or main). Merge its branch after item 14 is verified, then add the build item it proposes.
- 2026-11-18: spreadsheet design done on branch design/trip-spreadsheet (§28 docs/design/trip-sheet.md, template docs/trips/trip-template.xlsx, D-94, Q-18–Q-21). Orchestrator re-scanned both commits with gitleaks (clean) because the worktree's pre-commit gitleaks scanned 0 commits; fix item to queue: make the pre-commit hook work in git worktrees. Merge the branch after item 14 is verified (renumber D-94 if taken). Proposed build item: [H] trip spreadsheet importer (parser, resolvers, preview/commit API + CLI, RLS tables, matrix rows, preview UI, e2e; maybe 2 sessions; add defusedxml), after item 14; placement waits for Adam.
- 2026-11-18: Adam wants notes on individual stops and legs (today: Trip.notes, TripNote contributions on the trip only, and a short note per route version; nothing on stops or legs). Proposed fix item: [M] stop and leg notes (a notes field on each, editable by whoever can edit that stop/leg, private and never in public snapshots; editors in both shells), plus Notes columns in the spreadsheet's stops and legs blocks. Placement waits for Adam's answer (recommended: right after item 14, before the importer).
- 2026-11-18: item 14 done and verified (`./dev test-quick` 2239 + 104 passed; e2e adds a stop by city; 385,097 places loaded in dev). Batch 33 re-checked intact. Spreadsheet design branch merged; its decision renumbered D-95 because item 14 took D-94.
- 2026-11-18: Adam delegated: "answer yourself any you're confident in." The orchestrator answered G-1 to G-5 (recommended defaults; port 8784 checked free), Q-18, Q-19, Q-21 (defaults) and Q-20 (preview offers an unticked "create these people" option), and approved D-88 to D-95 (D-92/D-94 were never marked pending). Also decided: family members' own per-stop/leg notes are not added now. Still Adam's: G-6 (deleting real data, needed only at item 4) and whether the stop/leg notes item and the spreadsheet importer run before or after the go-live slice.
- 2026-11-18: Adam: "stop/leg notes first"; G-6: keep the GPS Timeline import, anything else in dev may be deleted. Added 14b [M] stop and leg notes (runs now) and 14c [H] spreadsheet importer (after 40e; Adam named only notes as going first). Item 4 now keeps the Timeline raw file.
- 2026-11-18: item 14b done and verified (`./dev test-quick` 2274 + 105 passed; batch 33 intact). Contributors can edit notes on their own legs through the API, but the UI doesn't offer it yet (item 21). Item 40a dispatched.
- 2026-11-18: item 40a done and verified (`./dev test-quick` 2314 + 105 passed; prod web healthy on 127.0.0.1:8784 only; trips.* → travel.* 301 with forwarded HTTPS; public host stays 404 at scope `tracker`; unknown host 400). The orchestrator added the 8784 port and `./dev prod` to CLAUDE.md (G-1) and approved D-96 under Adam's delegation. Known: dev `./dev restore-test` fails at step 4 on two synthetic raw files lost with the HDD (40b's pruning drops them). Item 40b dispatched with a 10:05 pm CST stop (Adam asked to stop around 10:15 pm).
- 2026-11-18: item 40b done and verified after a usage-limit stop and resume (`./dev test-quick` 2321 + 105 passed; rehearsal copy in prod: 1 account, batch 33 = 193,009 points, same as dev; dev untouched; no leftovers). Open gate: the encrypted backup needs AGE_RECIPIENT. Next: 40c dispatch 1 (build), which needs Adam's Authentik app/provider and the OIDC values in `.env.prod` to finish.
- 2026-11-23: Adam approved parallel lanes (Max plan): up to two builders at once in git worktrees (three after the Ryzen move), the orchestrator merging serially (D-98; ORCHESTRATION.md "Parallel lanes"). Added P1 [H] parallel readiness before 40c. The planner adds footprints and lane pairings next.
- 2026-11-23 (planner): added a footprint line and flags to every open item, with a key under the tiers. Reason: D-98 pairs items by footprint.
- 2026-11-23 (planner): rewrote the execution order as Lane A (the go-live chain) and Lane B (14c, 21, 27 …), with the expected pairs, a fill rule and where three lanes help after the Ryzen move. Reason: D-98; Adam's priorities, pauses and gates are unchanged.
- 2026-11-23 (planner): split 40c's first dispatch into 40c-1 [X] (build, in a lane) and 40c-2 [H] (deploy, discovery check, final copy; main checkout); the handover is now 40c-3 [H]. Reason: the build needs neither real data nor Adam's Authentik values, so it can run beside 14c-1.
- 2026-11-23 (planner): moved 40d before 40c-2 (either order allowed). Reason: 40d doesn't need the handover, and 40c-2 waits on Adam's Authentik values.
- 2026-11-23 (planner): 40d's local mode builds from the checkout and uses a throwaway DB. Reason: 40d can then run in a lane, and the go-live test never touches production's data.
- 2026-11-23 (planner): split 14c into 14c-1 (backend) and 14c-2 (preview UI), both in Lane B beside the go-live chain. Reason: the item already planned two dispatches; the halves pair with 40c-1 and 40d without delaying go-live.
- 2026-11-23 (planner): recorded 21's two dispatches as 21a and 21b with separate footprints; 21b takes 14b's leftover (participants editing notes on their own legs in the UI). Reason: NEXT.md queued that fix for item 21.
- 2026-11-23 (planner): P1 now seeds lanes' public reference data, joins the `valhalla` network, and proves `./dev e2e` in a lane. Reason: GeoNames pins can't be re-downloaded (D-94), and without the gazetteer, airports and Valhalla no lane can pass the e2e.
- 2026-11-23 (planner): 41a reviews main including Lane B's merges, and backend merges wait from 41a's start until 40e's smoke passes. Reason: 40e must deploy what 41a reviewed.
- 2026-11-23 (planner): Review pause B waits for 40e. Reason: from 40c-2 on, Adam's data is only in production, so he reviews 21 and 27 there.
- 2026-11-23 (planner): item 15 now builds every home-period endpoint, so item 16 is frontend-only. Reason: 16 can then run beside 18.
- 2026-11-23 (planner): split 32 into 32a [M] (T30 PWA polish) and 32b [H] (T32 upload docs, bearer-token photo upload). Reason: 32a needs only Q-8 (answered) and is frontend-only; 32b needs item 31 and is auth surface, so [H] (item 7's token pattern exists).
- 2026-11-23 (planner): pulled 32a and 30 forward to run beside 11 and 12 after Review pause B. Reason: both are frontend-only, don't wait on pause A, and would otherwise leave a lane idle.
- 2026-11-23 (planner): split 46 into 46a–46d (T16, T41, T42, T45, same order). Reason: as one item it spans flights, a new desktop app, the basemap and backend-wide typing, so it couldn't pair with anything.
- 2026-11-23 (planner): batched L-1 to L-5 for Adam, all PROPOSED. Reason: they interpret or amend D-98 and ORCHESTRATION.md, or set a production deploy cadence.
- 2026-11-23: Adam answered L-1 to L-5: defaults (yes to all). ORCHESTRATION.md and D-98 updated.
- 2026-11-23: item P1 done and verified (pushed, tree clean, `./dev test-quick` 2321 + 105 passed in the main checkout; two lanes ran test-quick at once, e2e green in a lane; lowest available RAM 3.7 GiB; lane ports from 8800, D-99). Dispatching 40c-1 [X] ∥ 14c-1 [H] in lanes.
- 2026-11-24: item 14c-1 done and verified in lane 2, merged (rebased on main, `./dev test-quick` 2472 + 105 passed in the main checkout; images rebuilt for defusedxml; dev migrated to history 0014 / trips 0008; batch 33 intact). D-100–D-102. Lane 2 takes 14c-2 next.
- 2026-11-24: item 40c-1 done and verified in lane 1, merged (rebased on main; its decisions renumbered D-100/D-101 → D-103/D-104 because 14c-1 took D-100–D-102; `./dev test-quick` 2580 + 105 passed in the main checkout). 40c-2 waits on Adam's Authentik values. Lane 1 takes 40d.
- 2026-11-24: item 14c-2 done and verified in lane 2, merged (rebased cleanly; `./dev test-quick` 2580 + 133 passed in the main checkout; e2e green twice in the lane, not run in the main checkout because it writes to the real dev DB). Lane 2 takes 21a.
- 2026-11-24: item 40d done and verified in lane 1, merged (`./dev test-quick` 2580 + 133 passed in the main checkout; local go-live smoke passed in the lane). D-105.
- 2026-11-24: moved 41a ahead of 40c-2. Reason: Lane A waits on Adam's Authentik values, and the review is on the critical path; 40c-2/40c-3 add little code, so a short delta review of them (and 41a's handover checks) runs before 40e. Lane 1 takes 27 beside 21a; backend merges are frozen until 40e's smoke passes.
- 2026-11-24: item 41a done (reviewer, in a worktree; merged docs only): 0 blockers, 6 fix soon, 11 minor. Re-scoped 42a [H → X] to the cheap fix-soon and minor findings that touch auth and exposure (F-1–F-3, F-6–F-11), to run before 40c-2. Reason: they'd otherwise ship to the internet and wait for item 43; the delta review covers 42a's diff.
- 2026-11-24: item 21a done and verified in lane 2, merged (`./dev test-quick` 2580 + 163 passed in the main checkout; e2e green in the lane). Left out: the trip status filter (OpenAPI enum name clash; fix item queued).
- 2026-11-24: item 27 done and verified in lane 1, merged (`./dev test-quick` 2580 + 182 passed in the main checkout; e2e green in the lane; D-106). Added 43a [M] small fixes beside 42a. Reason: 21b overlaps 42a's `trips` footprint, and 11/12 wait for Review pause B, so lane 1 takes queued fixes.
- 2026-11-24: item 43a done and verified in lane 1, merged (`./dev test-quick` 2580 + 184 passed in the main checkout). Split 14a into 14a-1 (geo loaders + reverse-geocoding service) and 14a-2 (stop names in trips/UI), and pulled 14a-1 forward into lane 1. Reason: 21b overlaps 42a's `trips` footprint and 11/12 wait for Review pause B; 14a-1 is geo-only, nothing a pause reviews, and its merge waits for 40e.
- 2026-11-24: item 42a done and verified in lane 2, merged (`./dev test-quick` 2696 + 184 passed in the main checkout; images rebuilt on refreshed digests; local go-live smoke passed in the lane). D-107–D-111. 14a-1 built in lane 1 (its D-107 renumbered D-112; merge after 40e). Added 43b [M] (hourly re-check UX, lane image tags) and folded the trip status enum fix into 21b; both build now, 21b merges after 40e.
- 2026-11-24: item 43b done and verified in lane 3, merged (`./dev test-quick` 2696 + 192 passed in the main checkout; `./dev e2e --recheck` green in the lane). D-120, D-121. Added 43c [X]: a save that meets the hourly re-check loses its form input; let writes through for a grace window. Reason: family members editing trips would lose work hourly.
- 2026-11-24: 21b built in lane 2 (backend quick 2811 passed, e2e green; merge after 40e). Added 43d [M] for the flaky TitleSearch test it found.
- 2026-11-24: item 43c done and verified in lane 3, merged (`./dev test-quick` 2744 + 192 passed in the main checkout; `./dev e2e --recheck` and the local go-live smoke, 101 checks, green in the lane). D-122. Added 43e [H] (forms hold the redirect), after 21b merges.
- 2026-11-24: item 43d done and verified in lane 4, merged (`./dev test-quick` 2744 + 193 passed in the main checkout). Lanes now idle: Lane A waits on Adam (exposure "go", Authentik values, AGE_RECIPIENT); 21b and 14a-1 wait for 40e; 11/12 wait for Review pause B; 43e waits for 21b.
- 2026-11-24: milestone check: full suite `./dev test` 2776 + 193 passed on main 0674b52.
- 2026-12-06 (autonomous run, docs/autonomous-run.md: no backend freeze, review pauses don't block): 14a-1 and 21b rebased and merged (`./dev test-quick` green after each; 21b: 2871 + 214 passed; OpenAPI unchanged by the rebase). `load_boundaries` run in dev (258 / 4,596 / 3,235 rows). Next: 11 ∥ 32a in lanes.
- 2026-12-06: item 32a done and verified in lane 2, merged (`./dev test-quick` 2871 + 227 passed in the main checkout; e2e incl. the new PWA check green in the lane). D-130. Lane 2 takes 43e [H].
- 2026-12-06: item 11 done and verified in lane 1, merged (`./dev test-quick` 2940 + 233 passed in the main checkout; e2e green in the lane; flights 0003–0004 applied in dev). D-123. Lane 1 takes 12.
- 2026-12-06: item 43e done and verified in lane 2, merged (`./dev test-quick` 2940 + 249 passed in the main checkout; `./dev e2e --recheck` green in the lane). D-131. Lane 2 takes 30.
- 2026-12-06: item 12 done and verified in lane 1, merged (`./dev test-quick` 2984 + 254 passed in the main checkout; e2e green in the lane; history 0015 applied and `coverage_backfill` run in dev: 4,487 days, 98 s). D-140. Lane 1 takes 15 (14a-2 waits: its fe:trips stop editor overlaps 30's fe:trips).
- 2026-12-06: item 30 done and verified in lane 2, merged (`./dev test-quick` 2984 + 292 passed in the main checkout; e2e green in the lane after rebasing on 12). D-150. Lane 2 takes 14a-2.
- 2026-12-06: milestone check (Review pause A's scope: history, flights, coverage; pause not blocking in the autonomous run): full suite `./dev test` 3017 + 292 passed on main 3dca9b5.
- 2026-12-06: item 14a-2 done and verified in lane 2, merged (`./dev test-quick` 3006 + 293 passed in the main checkout; e2e green in the lane on a rerun: the raw-history map wait failed once, flaky). D-170; trips 0009 applied and `geocode_places` run in dev. Lane 2 takes 28 beside 15. Pairing: 16, 18 and 23 overlap 15 (history or core.policy) and 24 needs 18 (T20), so 28 pairs with 15; their only shared file is the job registration in core/jobs.py, treated like the other one-line registrations (orchestrator resolves).
- 2026-12-06: item 15 done and verified in lane 1, merged (`./dev test-quick` 3095 + 293 passed in the main checkout; OpenAPI and client unchanged by the rebase onto 14a-2). D-160; history 0016 applied in dev; the detection job's first run on the real dev history made 7 home and 1 long-stay suggestions. Lane 1 takes 16.
- 2026-12-06: item 28 done and verified in lane 2, merged (`./dev test-quick` 3152 + 303 passed in the main checkout; e2e green in the lane). D-180. At the rebase the orchestrator merged both job registrations in core/jobs.py and moved `territory_stats` to 05:17 UTC (`home_periods` had 03:47); OpenAPI and client regenerated identical. Lane 2 takes 18 [X].
- 2026-12-06: item 16 done and verified in lane 1, merged (`./dev test-quick` 3152 + 331 passed in the main checkout; e2e green in the lane after rebasing on 28; the orchestrator resolved mobileTabs map-size rules and their test table). D-190. Lane 1 takes 29 (19, 22 and 24 wait for 18; 23 overlaps 18's core.policy).
- 2026-12-06: item 29 done and verified in lane 1, merged (`./dev test-quick` 3185 passed; frontend 336/337 with one MobileShell flake, 337/337 on rerun; e2e green in the lane). D-210. Added 43f [M] for that flake and the e2e map wait. Lane 1 takes 31 (23 overlaps 18's core.policy).
- 2026-12-06: item 18 done and verified in lane 2, merged (`./dev test-quick` 3272 + 337 passed in the main checkout; the orchestrator regenerated openapi.json and the client mid-rebase onto 29; final schema re-exported identical). D-200. Lane 2 takes 19.
- 2026-12-07: item 31 done and verified in lane 1, merged (`./dev test-quick` 3539 + 348 passed in the main checkout; e2e green in the lane on a rerun after the known 43f map-wait flake). D-220. The orchestrator merged the photo_sweep and trip_detection job registrations and the api.md rows at the rebase; OpenAPI and client regenerated identical. Lane 1 takes 23 (22 overlaps 19's fe:review).
- 2026-12-07: item 19 done and verified in lane 2, merged (`./dev test-quick` 3540 + 377 passed in the main checkout; e2e green in the lane after rebasing on 31). D-230. /flights' suggestion list folded into /review. Lane 2 takes 22.
- 2026-12-07: item 23 failed verification after rebasing on 19 and 31 (an unlabelled-font map layer from item 29 now reached by its e2e; its `MergeIn` schema name clashes with 19's); back to its builder; main held at 19. Item 22 done and verified in lane 2, merged (`./dev test-quick` 3581 + 387 passed in the main checkout; e2e green in the lane). D-250. Lane 2 takes 24 (its leg button touches fe:trips like 23's leg picker: it rebases onto 23 before its frontend part).
- 2026-12-07: item 23 done and verified in lane 1 after its fix round (text-font on the airport labels plus a scan test; `VehicleMergeIn` plus a unique-schema-name test), rebased twice, merged (`./dev test-quick` 3869 + 408 passed in the main checkout; e2e green in the lane). D-240. Added 43g [H] (apply the sheet version; Adam is about to enter many historical trips). Lane 1 takes 43f; 43g follows 24.
- 2026-12-07: item 24's first verification hit load-induced Vitest timeouts in unrelated tests (43f's deliberate stress loops, load 17 on 4 cores); main held. Item 43f done and verified in lane 1, merged (`./dev test-quick` 3869 + 408 passed; 30/30 flaky-set runs and 5/5 e2e under load in the lane). D-260. Item 24 then verified on top of it, merged (`./dev test-quick` 3940 + 414 passed). D-270; trips 0012 applied in dev. Lane 2 takes 43g, lane 1 takes 32b.
- 2026-12-07: item 43g done and verified in lane 1, merged (`./dev test-quick` 3969 + 425 passed in the main checkout; e2e green in the lane). D-280. Lane 1 takes 33.
- 2026-12-07: item 32b done and verified in lane 2, merged (`./dev test-quick` 4057 + 430 passed in the main checkout; e2e green in the lane). D-290; accounts 0006, media 0005 applied in dev. Outside its brief it made `BrowserSession` skip the CSRF check when no session cookie is sent (bearer writes got 403): added to the delta review's list. Lane 2 takes 44 (34–36 overlap 33's trips/core.policy; 44 is android/ and docs only).
- 2026-12-08: item 33 done and verified in lane 1, merged (`./dev test-quick` 4081 + 439 passed in the main checkout; e2e green in the lane). D-300: per-trip `access` block from `policy.trip_access`; found and closed a real gap (a Viewer who owns a trip could edit and delete it; trips 0013, matrix aligned). Lane 1 takes 34 [X].
- 2026-12-08 22:17: autonomous run window ended (Adam: until 22:00 Tue). 34 [X] and 44 [H] were stopped by the usage limit at ~02:00 Tue (resets 23:40) and stay in progress: re-dispatch 34 fresh, 44 with the interruption rule. Summary at the top of NEXT.md.
- 2026-12-12: run resumed (Adam: "continue orchestration in autonomous mode"); 34 and 44 resumed from their interrupted sessions. Full suite on main green (4116 + 439). D-301 (Adam): model and effort per item ([S]/[M] Sonnet, [H]/[X] Opus) with a step up after rework. Item 44 verified and merged (D-310): sent back once because a build from an empty Gradle cache failed dependency verification (5 BOM/parent POMs missing); fixed, `./dev android test` green in the main checkout, lint clean; no backend/frontend change, so the quick suite wasn't re-run (full suite just ran on its parent). Added 44b and 44c (companion token scopes, NEXT-44's B1–B3) and 43h (trip-sheet false warning, e2e leftovers, smoke expectations; after 34). 36 [X] to lane 2.
- 2026-12-12: item 34 verified and merged (D-320; `./dev test-quick` 4204 + 452 in the main checkout, lint clean; e2e green in the lane). trips 0014 applied in dev. It narrowed the matrix: an Admin can't merge two owners' trips (that would take a trip from its owner without their say, as D-17); across owners only the trip's owner acts, by joining. Delta review steps 20–21 added (34, 44). 43h [M, Sonnet high] to lane 1.
- 2026-12-13: item 36 verified and merged (D-330; `./dev test-quick` 4426 + 467 in the main checkout, lint clean; e2e green in the lane). Request access behind `TRAVEL_REQUEST_ACCESS` (on in dev/lanes, off in production); accounts 0007 applied in dev; OpenAPI regenerated after the rebase onto 34 (no diff). Delta review step 22 added. 45 [M, Sonnet high] to lane 2.
- 2026-12-13: item 43h verified and merged (D-340; `./dev test-quick` 4430 + 467 in the main checkout, lint clean; e2e green in the lane, leftovers counted equal before and after). First Sonnet-high item: merged clean on first verification. 35 [H] to lane 1.
- 2026-12-13: item 45 verified and merged (D-350; `./dev android test` green in the main checkout with dependency verification on, 114 tests; lint clean; android-only, so no quick suite). Second Sonnet-high item merged clean on first verification. 37 [H] to lane 2 (44b waits: it shares `trips` and `core.policy` with 35).
- 2026-12-13: item 35 verified and merged (D-360; `./dev test-quick` 4567 + 475 in the main checkout, lint clean; e2e green in the lane). trips 0015 applied in dev. Amends D-240: handing a vehicle to a person with an account now goes through an offer. Delta review step 23. 44b can't pair with 37 (both `accounts`), so 46a-1 [M, Sonnet high] to lane 1, narrowed to the two most common flight apps.
- 2026-12-13: item 37 verified and merged (D-370; `./dev test-quick` 4774 + 486 in the main checkout, lint clean; e2e green in the lane; the builder saw `TripEditPage.test.tsx` fail once under load, green on reruns and here: watch it). accounts 0008 applied in dev; OpenAPI regenerated after the rebase onto 35 (no diff). pywebpush/py-vapid are MPL-2.0, used unmodified. Delta review step 24. 44b [H] to lane 2.
- 2026-12-13: item 46a-1 verified and merged (D-380; `./dev test-quick` 4796 + 496 in the main checkout, lint clean; e2e green in the lane). Third Sonnet-high item merged clean on first verification. Nothing useful pairs with 44b (accounts, trips, core.policy) except optional items needing Adam's storage OK (46c) or of little use now (46b), so lane 1 runs the delta security review (41a's checklist steps 13–24, everything since bebcc18) read-only in a detached worktree: it's required before 40e anyway.
- 2026-12-13: delta security review done (docs/review/2026-12-13-delta.md, read-only at 4d7cf9c): no blockers, 2 new fix soon (D-1 map matching after transfer, D-2 flight re-import flags), F-4/F-5 carried (due in 40c-2 / 40e), 10 minor. Added 42b (now, lane 1) and 42c (after 44b).
- 2026-12-13: item 42b verified and merged (D-400; `./dev test-quick` 4808 + 499 in the main checkout, lint clean; e2e and the import-from-dev scratch test green in the lane). vehicles 0004 applied in dev. 44b was sent back: in the main checkout `test_coverage_api` trip comparison failed (Alice saw Google points: leaked test data), as in the builder's own run; 42b's run on main without 44b passed it. Rework rule (D-301): the next companion/token item stays at Opus high; no step down. Lane 1 waits for 44b (42c, 38 and 44c all share its areas).
- 2026-12-13: item 44b verified and merged after one send-back (D-390; `./dev test-quick` 4838 + 500 in the main checkout, lint clean, `./dev android test` green). Root cause of the failure: `tests/permissions/conftest.py` `build_family` dated points by a run-wide counter, so more families pushed Alice's point out of her segment; now a fixed time. accounts 0009 and trips 0016 applied in dev. Delta review step 25. 42c [H] to lane 1 (adds M-4's second half and the token context's `trips_trip` read width); lane 2 idle during it: 38 and 44c share its areas and the rest is optional.
- 2026-12-13: item 42c verified and merged (D-410; `./dev test-quick` 4897 + 501 in the main checkout, lint clean; e2e green in the lane). core 0004, core 0005, trips 0017 applied in dev; production's `VALHALLA_URL` is the compose service (passes 42c's new check). All delta-review findings fixed except F-4/F-5 (due in 40c-2/40e). Milestone: full suite on main. 38 [X] to lane 1 and 44c [H] to lane 2 (38 reads `history` only; 44c changes it).
- 2026-12-13: milestone full suite on main after the review fixes green (4932 + 501, `./dev test`).
- 2026-12-14: item 44c verified and merged (D-430; `./dev test-quick` 4918 + 502 in the main checkout, lint clean, `./dev android test` green; e2e green in the lane). accounts 0010, history 0017 applied in dev. Delta review step 26. Lane 2 idle until 38 merges: 39, the transfer-offer push and a `policy.can_import_with_token` wrapper all share 38's areas.
- 2026-12-14: item 38 verified and merged (D-420; `./dev test-quick` 5032 + 509 in the main checkout, lint clean; e2e green in the lane; OpenAPI regenerated after the rebase onto 44c (no diff)). public 0002 applied in dev. Delta review step 27. 39 [H] to lane 1; 43i [S, Sonnet medium] to lane 2 beside it: both touch `trips`, but in disjoint files (39 the sharing API, 43i only the transfer-offer notification hook), so I allowed the pair with explicit file boundaries.
- 2026-12-14: item 43i verified and merged (`./dev test-quick` 5042 + 509 in the main checkout, lint clean). First Sonnet-medium item: clean on first verification. 40 re-tiered [S] (docs only) and sent to lane 2.
- 2026-12-14: item 40 verified and merged (docs only; lint clean; the commands it names exist: `./dev vapid-keys` / `manage vapid_keys`, Django's `sendtestemail`, the hook's gitleaks image and `.gitleaks.toml`). Lane 2 idle: every remaining todo is Adam-gated (40c-2, 40c-3, 40e, item 4 after go-live), the final review 41 (after 39), or optional (46a rest awaits Adam's answer; 46b, 46c needs his storage OK, 46d overlaps every backend item).
- 2026-12-14: item 39 verified and merged (D-440; `./dev test-quick` 5082 + 516 in the main checkout, lint clean; e2e green in the lane; OpenAPI regenerated after the rebase (no diff); go-live.md conflict with 40 resolved into 40's section D). accounts 0011, public 0003 applied in dev. Delta review step 28. Every buildable item before go-live is done. Re-plan of 41 [R] (full review): replaced by a second delta review (4d7cf9c..HEAD, read-only, worktree) on top of 41a and the first delta review, which together covered everything before; dispatched now. 42/43 (fixes from 41) follow from its findings.
- 2026-12-14: second delta review done (docs/review/2026-12-14-delta-2.md, read-only at 5170e67): no blockers; 3 fix soon (S-1 trim convergence, S-2 pinless homes, S-3 stuck rebuild), 7 minor, all in public sharing (off in production); every earlier fix verified. Added 42d [H], to lane 1.
- 2026-12-14: item 42d verified and merged (D-450; `./dev test-quick` 5122 + 520 in the main checkout, lint clean; e2e green in the lane). public 0004 applied in dev. End-of-run full suite on main green (5157 + 520, `./dev test`). Autonomous run ended: every unblocked item is done; what remains is Adam-gated (40c-2, 40c-3, 40e, item 4) or optional and not started to save usage (46a rest, 46b, 46c, 46d). Summary at the top of NEXT.md.
- 2026-12-14: Adam asked for the optional items. Dispatched 46d [M] (lane 1, Sonnet high) beside 46b (lane 2, stepped up to [H]: the wrapper loads remote content and grants it IPC); 46c follows (storage check first). 46a's rest still waits on his answer. Also marked 41/42/43 done (replaced by the delta reviews and 42b–42d).
- 2026-12-14: item 46d verified and merged (D-460; mypy 209 files clean; `./dev lint` and `./dev test-quick` 5122 + 520 green in the main checkout after `./dev build`; no real bugs found). Lane 1 takes 46c.
- 2026-12-14: item 46b verified and merged (D-470; capabilities checked: commands only for the chosen origin, re-checked per call, no plugin commands; watched folder reads only plain .json names, links refused; `./dev lint`, `./dev desktop test` 26 passed and `./dev test-quick` 5122 + 534 green in the main checkout; e2e green in the lane). Orchestrator added its CLAUDE.md Commands line. Lane 2 idle: 46c runs in lane 1, 46a waits on Adam.
- 2026-12-14: item 46c verified and merged (D-480; `/basemap/` served by Django behind the login wall, allowlisted paths, symlinks refused; public `/pm/basemap/` only with `TRAVEL_BASEMAP_PUBLIC=on`; rebase docs conflicts with 46b resolved, its sizes moved to resource-budget §21.13; OpenAPI regenerated (no diff); `./dev lint` and `./dev test-quick` 5167 + 552 green in the main checkout after `./dev npm ci` for its two new packages; e2e and `e2e --basemap` green in the lane). Optional items done except 46a's rest (waits on Adam). Run ended; summary in NEXT.md.
- 2026-12-14: end-of-run full suite on main: 5201 passed, 1 flaky failure (rate-limit window boundary, passed 3/3 alone; added 43j [S]); frontend green. Hourly check-in cancelled.
- 2026-12-15: Adam made the age key; AGE_RECIPIENT set in `.env` and `.env.prod` (public key only), dev backup service recreated, `./dev prod up` applied it. `./dev backup-now` and `./dev prod backup-now` ran; `./dev prod restore-test` passed; dev's failed at step 4 on the two lost synthetic raw rows (known), and his real Timeline raw file round-tripped through age to its recorded SHA-256 by hand. Added 43k. His to-do page's Authentik item now carries a prompt for his infrastructure agent.
- 2026-12-15: Authentik set up by Adam's infrastructure agent (blueprint, own login flow with required passkey/TOTP, web + Android providers bound to travel-users; OIDC values in `.env.prod`, discovery checked). Dispatched 40c-2 [H] in the main checkout (deploy, discovery/JWKS from the container, final copy). Adam told to stop entering data in dev.
- 2026-12-15: item 40c-2 verified (main checkout; D-490): production at 25df4c7 with the Authentik values and the Android extra issuer/audience; discovery/JWKS from the prod container OK; `import-from-dev` 53 checks identical (only dev-member's synthetic rows pruned); smoke and an encrypted backup OK; quick suite 5169 + 552, lint green. BLOCKED-ON-USER: Adam's first sign-in over the SSH forward (NEXT-40c-2.md). Then 40c-3: rebind, `set_role … admin` (the copied account is a Member), F-4 against his real token. From now on data goes into production only.    - Status: done (2026-12-15)
