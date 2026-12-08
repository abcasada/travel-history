# NEXT-43g (fold into NEXT.md at merge)

- **43g done (D-280; trip-sheet.md §28.14):** trip-sheet review flags on /review open "Review the
  sheet's changes" (both shells; `?flag=` / `?trip=`; the trip page links its owner there). The
  diff is recomputed on every look (`GET /review/flags/{id}/sheet`). Apply all, some or none
  (`POST /review/flags/{id}/apply-sheet`, `seen`). Stale or replaced flags get 409. Writes go
  through the importer's `Writer` with a `Selection`; routes are untouched; removals happen only
  when ticked. Afterwards the link moves to this version (the same sheet is identical), the trip
  stays "edited" (the next changed sheet reviews again), and the apply is audited
  (`trip_sheet_apply`). Owner only. No migration.
- Changed leg rows in the diff (preview too) now show the people the sheet adds (`people`).
- The e2e's changed sheet fixture adds a stop. The run applies the notes only.
- Tests (lane, 2026-12-08): `./dev test-quick` exit 0 (3969 + 425), `./dev lint` exit 0,
  `./dev e2e` exit 0. Matrix now 122 actions.
- For Adam to review: the panel on /review after re-importing an edited sheet trip.
