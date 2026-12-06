# NEXT-18 (item 18, T20 core: trip detection and data integrity)

Lane 2, worktree ../travel-history-lanes/18, branch item/18. In progress.

Done (committed): trips 0010 + flights 0005 (TripDetection, candidates owner-only, detection
guard); travel/history/trip_detection.py; travel/trips/detected.py (writer, `run`, job body);
travel/flights/matching.py; candidates confirm (locks) / reject / split (stops) / merge;
review API travel/trips/review_api.py (`/review/candidates`, confirm, reject, split,
`/review/merge`, `/review/detect`, `/review/flags`, resolve); job `trip_detection` 04:07 UTC;
tasks history.detect_trips (after Timeline/GPX imports, flight imports that made candidates,
own confirmed home/long-stay changes); `./dev manage detect_trips`; tests
tests/test_trip_detection.py, tests/permissions/test_review_api.py (green).

Left: OpenAPI + client regen; scale run (tests/scale/trip_scale.py); docs (trip-detection.md
as built, api.md, permissions.md §6.3/§6.4, phases.md 4.2, PLAN.md, decisions.md D-200);
quick suite + lint; push.
