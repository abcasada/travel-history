# NEXT-14a-2

Item 14a-2 [M] (offline stop names, D-170). Branch `item/14a-2`, lane 2.

## Done

- Trips migration 0009: `Place.region_code` (ISO 3166-2), `near_geonames_id`, `geocoded_at`.
  Existing place policies cover the columns (RLS test in tests/permissions/test_stop_names.py).
- `travel/trips/geocode.py` `apply_reverse(place, name=…)`: called in `services._new_place`
  (unnamed → "near <town>, …", source `geocoded`) and in the sheet commit's `place()` (codes only).
- `GET /reference/reverse?lon=&lat=` (`reverseGeocode`; any signed-in family role; 60/min/user).
  OpenAPI + client regenerated.
- Stop editor (`StopsEditor`, shared by both shells): a map pick or typed coordinates asks the
  endpoint; the label fills an empty/suggested name, or is offered as a "Use “…”" button over a
  typed one. `test/fetch.ts` routes may now take `body` as a function of the URL.
- `./dev manage geocode_places [--redo] [--user <id>]` backfill (idempotent; never renames; skips
  names for places used by sheet stops).
- e2e: a fourth stop from typed coordinates (38.80, -97.55) must get "near Salina, Kansas, United States".
- Docs: decisions D-170, PLAN.md line, data-model, api, statistics §15.1, phases 6.1 ✅.

## For the orchestrator at merge

- After merging: run `./dev manage migrate` then `./dev manage geocode_places` in dev (codes all
  existing places, names only unnamed non-sheet ones); production after its next deploy:
  `./dev prod manage geocode_places` (after `load_boundaries`).
- First e2e run in the lane failed once at the raw-history map canvas wait (line ~313, before
  any of this item's steps' effects; a console 401); the rerun passed. Looks flaky, unrelated.

## For item 28 (territories)

- Each stop's place carries `country_code` (Natural Earth ISO alpha-2 when a boundary holds the
  point), `region_code` (ISO 3166-2, `geo_region.iso_3166_2`), `county_geoid`
  (`geo_uscounty.geoid`), `near_geonames_id`, `geocoded_at`. `admin1_code` is NOT ISO 3166-2
  (gazetteer/airport code); don't count by it.
- Places geocoded before boundaries were loaded have `geocoded_at` set but empty codes: run
  `geocode_places --redo` after any boundary (re)load, or have item 28 rebuild codes itself.
- Countries with Natural Earth ISO -99 (e.g. the synthetic "XDZ") get no `country_code` from the
  boundaries; the old code (if any) stays.

## Results (lane 2, 2026-12-06)

- `./dev test-quick` exit 0: backend 3006 passed (33 slow deselected), frontend 293 passed + type-check.
- `./dev lint` exit 0. `./dev e2e` exit 0 (second run; see the flaky note above).
