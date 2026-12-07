# NEXT-22 (item 22: T20 polish + T10 trip comparison; D-250)

Handoff for the orchestrator; fold into NEXT.md at merge.

- **Built:** detection settings on `/review` ("Detection settings" disclosure; `GET`/`PUT
  /review/settings`, strict ranges, save queues detection); detections overlapping a hand-made
  confirmed trip (no detection evidence, no exact-timed legs in the detection's time) become
  candidates with `suggested_for`, "Add to …" / Shift+A (`POST /review/candidates/{id}/attach`);
  unused detection places deleted after a reject and at the end of each run
  (`Place.made_by_detection`, **trips migration 0011**, backfills `timeline` places); `trips-v2`;
  the bake-off trip comparison (`GET /history/bakeoff/trips`, section "Trips" on
  `/app/history/bakeoff`; `summary.trip_comparison` is now `available` / `no_tracking` /
  `no_home_reference`). OpenAPI + client regenerated.
- **At merge:** trips 0011 applies in dev (and production on its next deploy). If item 23 also
  added a trips migration numbered 0011, renumber one and fix its dependency. D-250 may need
  renumbering. The first detection run after deploy rebuilds every unreviewed candidate once
  (algorithm bump; same ids).
- **For Adam (review batch):** the settings on `/review` (defaults unchanged; tune on real data);
  once homes are confirmed, his hand-typed and sheet trips without timed legs will collect
  "Overlaps your trip" suggestions in the queue (Add, Accept or Reject each); the "Trips"
  comparison on the bake-off page once self-hosted tracking runs beside Google.
- **Open notes:** a detection place the user reused on their own stop is deleted once that stop
  goes (it's still detection's); `geocoded` places detection made before 0011 stay unmarked
  (never cleaned). The comparison runs detection twice per request (≤ 400 days, without planning
  legs; not timed at scale); store it if real data makes the page slow. Fixed rules (return
  20 min, departure ≤ 30 min, 72 h silence, unlocated nights, walk < 2.5 m/s) stay fixed until
  real data says otherwise.
