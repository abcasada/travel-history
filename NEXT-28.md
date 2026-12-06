# NEXT-28 (item 28, T27 territory stats; lane 2, branch item/28)

Handoff for the orchestrator. Fold into NEXT.md at merge, then delete this file.

## Done

- D-180 (take the next free number at merge if 180 is taken; also in PLAN.md's decision list).
- New app `travel.stats` (migrations stats 0001, 0002 RLS); geo migration 0006
  (`geo_territory`, `geo_territorypiece`). `load_boundaries` now ends with `build_territories`.
- `core/jobs.py`: one registration only, `territory_stats` (Admin + Member, cron 47 3 * * *,
  body `travel.stats.territories.refresh_owner`). No `core.policy` change.
- API `GET /stats/territories`, `GET /stats/territories/shapes`; OpenAPI + client regenerated.
  The later merge of item 15 must regenerate them again after its rebase.
- fe: `frontend/src/stats/` (StatsPage, StatsLayers, filter, geo); /stats replaces the
  placeholder; mobile Me tab lists "Statistics" first; `/stats` belongs to the Me tab, map half.
- Tests: tests/test_territory_stats.py (geometry, people, dwell, cache, job),
  tests/permissions/test_territory_stats_api.py (API + RLS per actor), Vitest in src/stats,
  e2e opens /stats in both shells (screenshots out/stats.png, out/mobile-stats.png).
- Scale: tests/scale/territory_scale.py (rolled back; resource-budget.md §21.7): 460 trips,
  7.5 M road vertices, full recompute 49 s, no-op refresh 0.4 s, API stale check 0.65 s.

## After merge (dev and production)

- `./dev manage migrate`, then `./dev manage build_territories` (22 s; or a fresh
  `load_boundaries`). Production: the same with `./dev prod manage …` after its next deploy
  (after `load_boundaries`, which it still needs from 14a-1; that now builds territories too).
- Then `./dev manage rebuild_territories` (or wait for 03:47 UTC, or open /app/stats: it queues
  the refresh for stale trips). Places geocoded before boundaries count by a fresh lookup, so
  `geocode_places` isn't required first, but it keeps labels and stats consistent.

## Open notes

- The owner counts only as a participant: trips where Adam didn't add himself count for no one
  (by design of §15.2's "per person who took part"; worth a line in Adam's review batch).
- The API's stale check runs on every GET (0.65 s at 460 trips in the scale set); if it gets
  slow with real data, cache "last checked" per person or check only on a timer.
- Map fit: a country set that includes the US fits the world (the Aleutians cross ±180°).

## For item 29 (distance and flight stats)

- Put it in the same `stats` app and router (`travel/stats/api.py`, tag `stats`) and page
  (`frontend/src/stats/StatsPage.tsx`: add a section or level-style tabs; filters already in the
  URL via `stats/filter.ts`: person, year, mode, level).
- Reuse the pattern: per-trip derived rows with `app.can_view_trip(trip)` read / owner-only
  write, refreshed by `refresh_owner`'s fingerprint (extend `fingerprint()` inputs or add a
  second cache table refreshed in the same pass; bump `ALGORITHM_VERSION` when rules change).
  Distances may not even need a cache: `route.length_m` of each leg's current route and
  great-circle `leg.distance_m` for flights sum fast with plain SQL under RLS.
- `leg_people()` in `travel/stats/territories.py` gives effective participants per leg (same
  rule as `trips.services.participation`) from batch-loaded inputs (`load()`).
- Flight stats: airports via `leg.origin_airport`/`destination_airport`, airlines, aircraft
  types, cabin classes are on `trips_leg`; flight records are raw history (own only), so count
  legs, not records.
