# NEXT-18 (item 18, T20 core: trip detection and data integrity)

Lane 2, worktree ../travel-history-lanes/18, branch item/18. Done; for the orchestrator to verify
and merge. Decision D-200 (renumber at merge if taken); design trip-detection.md §11.10.

**Built.** trips 0010 + flights 0005 (`trips_tripdetection` own-only; candidates owner-only in
RLS and policy whatever their visibility; `detection` system context + guard triggers);
`travel/history/trip_detection.py` (what a trip is); `travel/trips/detected.py` (`run`, the
writer, `after_confirm` hook); `travel/flights/matching.py`; `travel/trips/candidates.py`
(confirm locks, reject, split keeps stops, merge); `travel/trips/review_api.py` (`/review/*`);
job `trip_detection` 04:07 UTC; task `history.detect_trips` after Timeline/GPX imports, flight
imports that made candidates, own confirmed home/long-stay changes; `./dev manage detect_trips`;
OpenAPI + client regenerated. Tests: tests/test_trip_detection.py,
tests/permissions/test_review_api.py, test_user_jobs (registry). Scale: tests/scale/trip_scale.py.

**At merge / in dev.** Migrations trips 0010 and flights 0005. Nothing is detected for a user
until they have a confirmed home period (the real dev history has 7 suggestions, none confirmed:
Adam confirms them on item 16's page, which queues detection for their range by itself; or run
`./dev manage detect_trips --user <id>` afterwards). A first full run on the real history takes
a few minutes (places are reverse geocoded once); later runs reuse them.

**For item 19 (keyboard review queue, frontend).** Use `GET /review/candidates` (legs, stops,
`detection.evidence`, `previous_id`/`next_id` for "merge with neighbour"), `POST
/review/candidates/{id}/confirm|reject|split` (`{after_leg_id, title?}`), `POST /review/merge`
(`{ids}`), `POST /review/detect`, `GET /review/flags`, `POST /review/flags/{id}/resolve`
(generated hooks in `src/api/generated.ts`). The flights page's `/flights/candidates` still
works (same actions underneath). Bulk tag / purpose after accepting can reuse `POST
/trips/bulk`. Split refuses candidates with notes, photos, tracks or contributed legs (none on
fresh candidates). "Apply the sheet version" for trip-sheet flags is still open (14c note).

**For item 22 (tuning, trip comparison).** Thresholds are the `trip_detection` preference
(`PUT /preferences/trip_detection`, validated in `trip_detection.parse_settings`); a settings UI
and tuning on real data are open. Fixed rules worth checking on real data: return = 20 min at
home, departure ≤ 30 min before the first away sample, 72 h silence ends a trip, unlocated nights
inferred away at ≥ the day-trip distance on both sides, walk < 2.5 m/s. Detections overlapping a
confirmed trip are dropped (rule 7); offering their legs/stops as a suggestion on the confirmed
trip would help trips typed by hand. Bump `trip_detection.ALGORITHM` when rules change: unreviewed
candidates rebuild; confirmed ones aren't flagged for it (only for history changes).

**For item 24 (map matching).** Detected legs carry route version 1 of kind `gps` (engine
`history`). Hook: `travel.trips.detected.after_confirm(trip)` (called by `candidates.confirm`);
queue matching there for `MAP_MATCH_MODES` legs whose current route is still kind `gps`; insert a
new `map_matched` version (rule 5). Detection runs under the `detection` context and may not touch
confirmed trips; map matching must run outside it (as the owner, normal context).

**Open notes.** Places detection creates for candidates later rejected stay as the owner's
unused places (harmless; a cleanup could drop unused `timeline`/`geocoded` places).
