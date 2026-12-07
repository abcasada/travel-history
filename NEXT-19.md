# NEXT-19 (item 19, T20: the keyboard review queue)

Lane 2, worktree ../travel-history-lanes/19, branch item/19. Decision D-230 (renumber at merge if
taken); design trip-detection.md §11.11, ui.md §18.4.

**Built.** `frontend/src/review/`: `/review` (both shells; phones reach it from the History page,
History tab, map hidden) lists every candidate with plain-words evidence, legs, stops; desktop map
preview (`ReviewLayers`, `GET /trips/map?status=candidate`, neighbours in grey). Keys: j/k, a, r r,
m / Shift+M, s (j/k, Enter), o/Enter, then t / u / 1-7 on the trips accepted on the visit (trip
list's BulkBar, `listed` now takes `{id, title}`). Review flags listed with plain words and
"Mark reviewed". "Detect again" with a no-home note. `/flights` keeps counts and "Group flights"
and links to `/review?source=flight_import` (its own list is gone; `/flights/candidates`
endpoints stay). Shortcuts adapter: one shared listener per target, so the shell's `g r` is never
also the queue's `r`.

**No API, migration or permission change.** Backend: `e2e_cleanup` also forgets rejected
candidates inside a fixture's time span for the account that imported it; `./dev e2e` runs it for
the new `e2e/fixtures/timeline-trips-synthetic.json` too (`scripts/make_e2e_trip_timeline.py`).
`scripts/make_e2e_trip_sheet.py` also builds `trip-sheet-synthetic-changed.xlsx` (the flag step).

**Not built (D-230):** `z` undo (no reversible review action in the API); "apply the sheet
version" for trip-sheet flags (needs a backend apply path with rule-7 checks: a later item).

**For Adam to review:** /review in dev once his homes are confirmed (the first detection run on the
real history takes a few minutes): evidence wording, the keys, and whether accepted-then-tag fits
his flow.
