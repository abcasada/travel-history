# NEXT-29 (item 29, T28: distance and flight stats)

Status: done on branch `item/29` (lane 1), awaiting the orchestrator's merge. D-210 (renumber at
merge if taken).

- **Built:** `travel/stats/distances.py` (reads the person's legs under RLS, sums), `GET
  /stats/distances` and `GET /stats/flights` in `travel/stats/api.py`; page sections
  `frontend/src/stats/DistanceStats.tsx`, `FlightStats.tsx`, unit helpers `units.ts` (preference
  `distance_unit`, miles by default), airports circle layer in `StatsLayers.tsx`. No migration, no
  cache, no new policy function. OpenAPI and client regenerated (the later merge with item 18
  regenerates them again after its rebase).
- **Lengths:** the current route's stored `length_m` (measured with ST_Length at save; 0.3 s per
  request at the item-28 scale set vs 13.7 s measuring again: resource-budget.md §21.8). Flights:
  great circle between airports. Legs without a route are excluded and counted.
- **Scale script:** `tests/scale/distance_scale.py`; `territory_scale.py`'s builder became
  `build(user, rng)` (shared, behaviour unchanged).
- **For item 23 (vehicles):** `by_vehicle` already groups by `leg.vehicle_id` and names vehicles
  the caller can see (`str(vehicle)`); item 23 needs: the leg vehicle picker (TODO in
  `toLegPayload`), folding merged vehicles (`merged_into`) into their target in
  `distance_summary`, maybe a link from each row to the vehicle page, and a test that a hidden
  vehicle stays unnamed ("A vehicle you can't see").
- **For Adam to review:** /app/stats Distances and Flights sections (both shells) and the airports
  on the map; the record-fill rule (a linked flight record fills a blank airline/aircraft/class
  only for its owner, so other viewers may see "Not recorded").
- **Tests (lane 1):** `./dev test-quick` 3185 + 337 passed, `./dev lint` clean, `./dev e2e` green (exit codes captured; distances/flights checks in both shells; screenshot `e2e/out/stats-distances.png`). The scale set stores `length_m=1.0` for road routes, so its km total is meaningless; only the times count.
