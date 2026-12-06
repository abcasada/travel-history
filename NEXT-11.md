# NEXT-11 (handoff for the merge of item 11)

- **Done:** T14 + T15 (milestones 3.3, 3.4) on synthetic data, D-123 (renumber at merge if taken).
  `flights_flightlink` (migrations flights 0003, 0004 RLS), grouping after every flight import and
  on `POST /flights/group`, private candidates reviewed on `/app/flights` (confirm / split /
  reject; endpoints `/flights/overview`, `/flights/candidates[/{id}/confirm|split|reject]`),
  128-point great-circle routes for every flight leg (split at ±180°, unwrapped on the map),
  Timeline FLYING dedupe into `leg.source_segments` (after grouping and every Timeline import).
- **Migrations:** flights 0003_flightlink, 0004_flightlink_rls. Run `./dev manage migrate` in dev.
  Existing flight legs in dev (typed or from the trip sheet) get their arc when the leg is
  saved or when their owner runs "Group flights" on /app/flights (`arcs_added`).
- **OpenAPI + client regenerated** (`frontend/src/api/openapi.json`, `generated.ts`): the other
  lane's merge must regenerate after rebase if it also changes the API.
- **For item 18 (trip detection):** skip Timeline segments found in any leg's `source_segments`
  (`travel.flights.dedupe.linked_segment_ids`).
- **For item 19 (review queue):** reuse `travel/trips/candidates.py` (confirm, split, reject) and
  `policy.can_review_candidate`; split refuses trips with stops, notes, media, tracks or
  contributed legs for now. Flight-record participants' names aren't applied to trips yet.
- **For Adam to review:** `/app/flights` after importing a flight template (synthetic until his
  spreadsheet arrives).
