# NEXT-12 (item 12, T10: daily coverage + bake-off page; lane 1)

Handoff for the orchestrator; fold into NEXT.md at merge.

- **Built (D-140; renumber at merge if needed):** `travel/history/coverage.py` (per local day and
  series: each point source + groups `google`/`tracking`; zone home period → points → account
  `time_zone` → UTC; DST-aware hour indexing; `hours_covered` with stationary stretches and Google
  segments; ≥ 95 %-of-days summary), history migration 0015 (reshapes the never-written
  `history_coveragereport`; RLS policy unchanged), `coverage_reports` job (04:37 UTC, last 4 days),
  `history.refresh_coverage` task deferred after Timeline/GPX imports, `./dev manage
  coverage_backfill --from --to [--user]`, API `GET /history/bakeoff`, `GET
  /history/bakeoff/days/{day}`, `POST /history/bakeoff/refresh`; page `/app/history/bakeoff`
  (linked from History, both shells), Vitest, e2e step.
- **Backfill timing:** 471,650 synthetic points over 10 years → 3,653 days in 11 s (slow test
  `test_backfill_of_years_of_history_is_fast`).
- **After merge, in dev:** run `./dev manage migrate` (via `./dev up`), then
  `./dev manage coverage_backfill --from <first Timeline day> --to <yesterday>` to fill Adam's
  history (it runs as the owner role but filters by owner explicitly). The page also stores the
  browser's zone as `time_zone` the first time it opens.
- **OpenAPI/client regenerated on item/12;** if main changed the API since, regenerate after the
  rebase.
- **For item 22 (trip comparison):** `coverage.summarize` returns the coverage half; the API's
  `summary.trip_comparison` is `"pending"`; the page says the trip comparison isn't built yet.
- **Home-period zones** need GeoNames loaded (nearest place within 50 km); without it days fall
  back to the points' zone (also GeoNames) and then the account zone.
