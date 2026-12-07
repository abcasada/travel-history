# NEXT-24 (item 24, T22: map-matched routes for drive legs)

Handoff for the orchestrator; fold into NEXT.md at merge.

- **Done (D-270; numbered D-270 here, renumber at merge if needed):** routing.md §13.3 as built.
  `travel/routing/matching.py` (pure matcher), `providers.valhalla_trace`,
  `travel/trips/map_matching.py` (attempts, worker, backfill), task `trips.map_match_leg`
  (lock `map-matching`), `detected.after_confirm` now queues matching, job `map_matching`
  (04:57 UTC, ≤ 20 legs/user), `GET`/`POST /legs/{id}/routes/match`, "Match to roads" on the
  trip page's drive and bus legs (shared by both shells). Migration **trips 0012_map_match**
  (`trips_mapmatch`, owner-only RLS, `app.leg_points_owner`). OpenAPI + client regenerated.
  Rebased onto main after item 23 merged (no conflicts).
- **Tests:** `tests/test_map_matching.py` (thin, windows, stitch, gaps, coverage),
  `tests/test_map_match_jobs.py` (version insertion, old version untouched, fail-soft reasons,
  superseded, confirm hook, backfill, stats follow), `tests/test_map_matching_valhalla.py`
  (slow, real Kansas Valhalla, skips when unreachable), `tests/permissions/test_map_match_api.py`
  + 4 matrix rows, `frontend/src/trips/MapMatchButton.test.tsx`.
- **Measured** (resource-budget.md §21.10): 597 km synthetic drive, 5 requests, 5.3 s,
  Valhalla 116 → 205 MiB.
- **For the main checkout after merge:** `./dev manage migrate` (trips 0012). Existing
  confirmed detected trips in dev get matched by the nightly job (or
  `./dev manage shell` → `travel.core.jobs.run_job("map_matching")`); only legs inside Kansas
  match, others fail soft as `outside_coverage` and are retried when the coverage changes.
- **Open / later:** real-history tuning (sparse Timeline points may give many flagged gaps;
  the skip-ahead can drop a few matchable points after an unmatched stretch); the route page
  could draw flagged gaps differently (they're in `sources[0].gaps`, indexes into thinned
  points, not coordinates); no e2e step for the button (needs points + Valhalla in the e2e
  stack).
- **Verified in the lane (2026-12-07):** `./dev test-quick` backend 3,940 passed; frontend 414
  passed (two load timeouts in the first combined run passed on rerun and in `./dev
  test-frontend`, exit 0); `./dev lint` exit 0; `./dev e2e` exit 0 (the first try hit
  "sign-in service unreachable" right after the web container restarted; the rerun passed).
