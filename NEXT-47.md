# NEXT-47 (person nicknames, the Admin's owner change, trip-sheet check)

Branch item/47 (lane 1), rebased on main after 43jkl (D-510). D-500 in docs/decisions.md.
Verified 2026-12-15: quick suite 5289 + 561 passed, lint (ruff, mypy, Biome) clean, lane e2e
green (the first e2e attempt failed to reach the lane's Chrome on port 9223, a startup race;
the retry passed).

## Built

- **Nicknames:** `person.nickname` (accounts 0012), API in/out (`PersonOut`, `PersonIn`,
  `PersonPatchIn`, trips `PersonRef`, stats and vehicle owner refs, merge preview people),
  `people/label.ts` (`personLabel` "Nickname (Full Name)", `matchesPerson`) used on every person
  display and picker in both shells; People page edits it; the trip page's participant picker
  has a "Find" box (name or nickname). Trip-sheet People match full name or nickname
  (ambiguous → `ambiguous_person`). Leak test: nickname sentinels (incl. a consenting
  participant).
- **Admin owner change:** trips 0018 (`app.can_reassign_trip`, `app.can_own_trips`,
  `app.reassign_trips`, `app.reassign_trips_core` owner-role only), `policy.can_reassign_trip`,
  `can_own_trips`, `access.reassign`; `GET /transfers/reassign/owners`,
  `POST /transfers/reassign`; "Change owner…" on the trip page and the Admin's bulk bar;
  `manage reassign_trips` (dry run by default). Matrix row `reassign_alice_family_trip`.
- **Trip-sheet:** approximate Start/End, everyday stop-kind words, `Review` / `Needs review`
  field → an `other` review flag with the note (once per note); /review shows it; the trip
  page's banner wording covers it; template rebuilt (scripts/make_trip_template.py).

## For the merge / Adam

- Production after deploy: migrations accounts 0012 and trips 0018 (no data change).
- Adam's flow for the family trips: import the sheet as himself, then, once his father's account
  exists (Member), either select the trips on the trip list → "Change owner…", or on the server
  `./dev prod manage reassign_trips --to <father's email> --owner <adam's email> --before 2019-01-01`
  (dry run), then the same with `--execute`. Re-importing that sheet later skips moved tabs.

## Bigger gaps (suggested items, not built)

- **Travellers on a stop** (who was at a stop when not everyone went): needs a stop–person
  table, RLS, API, UI, sheet column. Today: leg People cover who travelled each leg.
- **A campground kind of its own** (or free per-stop tags): today campground → lodging; the word
  can go in the stop's Name. Needs a `stop.kind` choice (migration), UI labels, stats.
- **Approximate stop and leg times** (`~1987-06` on a stop): `time_precision` has the value but
  the sheet's local-time parser and the UI's date formatting don't handle it.
- Optional: show "Nickname (Full Name)" in the trip-sheet preview's people lists (it shows the
  resolved full name today); a fresh-sign-in requirement for "Change owner" if Adam wants one.
