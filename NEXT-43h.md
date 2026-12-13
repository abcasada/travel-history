# NEXT-43h (branch item/43h; fold into NEXT.md at merge)

Item 43h [M] done (2026-12-13, lane 1). No API change (no OpenAPI regeneration); no migration.

1. **Trip-sheet round trips (D-340).** `parse.py::_single_visit_stops` + `check_chain`: "departs before
   arriving at" and "arrives after leaving" apply only to stops the tab's legs reach/leave once
   (event string A, D or AD in leg order). A stop visited twice (round trip back to the first stop,
   out-and-back) has one Arrive/Depart that can't bind both visits, so both checks skip it; broken_chain
   and out_of_order still run on every leg. Tests: three new in `test_trip_sheet_parse.py`
   (round trip with and without Arrive, mid-trip revisit, real inversions still warn); `test_chain_warnings`
   changed its degenerate 9->9 flight to 10->10 (row 9 is now a single visit and still warns).
   trip-sheet.md §28.5 wording updated. Known gap: a once-visited stop's window is still checked, a
   twice-visited stop's is never (inversion there shows only through the leg-order warnings).
2. **e2e leftovers.** The brief's three (done trip-sheet batch, "E2E Sheet Cousin", tag `e2e`) were
   already removed by `e2e_cleanup`/`remove_e2e_leftovers` (42a, F-11) in this lane: the first
   e2e left none of them, the second removed run 1's... (see counts below). What still leaked:
   the e2e's places ("E2E Start/End/Sheet Start/Sheet Lake", unused by any stop or leg) and one
   revoked "E2E phone" token plus its posted point per run. `remove_e2e_leftovers` now deletes those
   too (places only when nothing references them; tokens only revoked ones named "E2E %", with their
   points: points are append-only, so deleted first, not nulled). Test: extended
   `test_e2e_cleanup_removes_the_sheet_step_leftovers_in_every_account`.
   By design still left (next run reuses them, rule 12 / duplicate check): the first upload of each
   Timeline fixture (3 batches) and what history derived from it (its two places, a suggested home).
   The E2E dev person "Dev Member" is the sign-in account, not an e2e creation.
3. **golive-smoke.sh robots.txt/404:** already correct (fixed by 40d, D-105): remote mode accepts
   Cloudflare's managed robots.txt (200 with `user-agent:`) or 404, and bare Cloudflare 404s only with
   `--scope tracker`; scope `all` expects the app's 404 with its headers. Left unchanged; not run
   against any real host.

Counts (lane DB, `./dev e2e` runs; counts via psql before / after): see the report; run 3 after the
cleanup change is recorded below.
