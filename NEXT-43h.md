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
2. **e2e leftovers.** The three in the brief (done trip-sheet batch, "E2E Sheet Cousin", tag `e2e`) were
   already removed by `e2e_cleanup` (42a, F-11); what still leaked per run: the e2e's places (E2E Start/End,
   E2E Sheet Start/Lake, and two "Salina" stops named by the city search / offline namer), plus one
   revoked "E2E phone" token and the point it posted. `remove_e2e_leftovers` now deletes the unused places
   named "E2E %" (not if a stop or leg uses one) and revoked tokens named "E2E %" with their points
   (append-only, so deleted first, not nulled); `e2e/smoke.mjs` renames the two Salina stops to
   "E2E Salina, KS" / "E2E near Salina" after checking the auto-names, so the cleanup finds them. Test:
   extended `test_e2e_cleanup_removes_the_sheet_step_leftovers_in_every_account`.
   Proof (lane DB, psql counts of batches/tokens/flags/homes/persons/places/rejected/sheet batches/links/
   tags/trips): a full `./dev e2e` run 4 went from 3/0/0/0/1/0/0/0/0/0/0 to the identical row. The 3
   batches are the first upload of each Timeline fixture, kept on purpose (the next run's duplicate check,
   rule 12); the one person is the dev-member sign-in's own. Earlier runs 1-3 showed the leaks
   (run 2 left 2 tokens and 6 places; run 3 left 6 places).
3. **golive-smoke.sh robots.txt/404:** already correct (fixed by 40d, D-105): remote mode accepts
   Cloudflare's managed robots.txt (200 with `user-agent:`) or 404, and bare Cloudflare 404s only with
   `--scope tracker`; scope `all` expects the app's 404 with its headers. Left unchanged; not run
   against any real host.

Acceptance in the lane: `./dev test-quick` EXIT=0 (4208 backend, 452 frontend), `./dev lint` EXIT=0, `./dev e2e` EXIT=0 (run 4).
