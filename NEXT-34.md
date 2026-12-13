# NEXT-34 (item 34, T35: duplicate check, join, merge tool; D-320)

Lane 1, branch `item/34`. Fold into NEXT.md at merge, then delete this file.

## Done
- **Duplicate check** (`travel/trips/duplicates.py`): confirmed trips the caller can see,
  overlapping by at least half of the shorter trip, sharing at least half of the smaller trip's
  people (trip-level + leg includes), or the same owner when either lists nobody. Offered on the
  trip page and the edit page (`DuplicateOffers`, when `access.merge` or `access.join`) and as
  "Possible duplicates" on /review (`GET /trips/duplicates`, each pair once); "Not the same
  trip" = per-user dismissal (`trips_tripduplicatedismissal`, own-only RLS + `upload_token_scope`).
- **Merge** (one owner's two trips; Admin/Member who may edit both; earlier-made stays by
  default) and **join** (one's own trip into someone else's trip one is on, as contributions):
  `app.merge_trips` / `app.join_trip` (SECURITY DEFINER, trips 0014) check
  `app.can_merge_trips` / `app.can_join_trip` (= `policy.can_merge_trips` / `can_join_trip`),
  lock both trips (`app.lock_trips_for_merge`, refuses non-mergers and pending transfers), move
  rows in place, delete the other trip, audit `trip_merge` / `trip_join`. Photo files are
  hard-linked into the survivor's folder before commit (`media.store.adopt`), the old folder
  deleted after; the survivor owner's territory refresh is queued.
- **API** (`travel/trips/merge_api.py`, registered *before* the trips router in config/api.py:
  Ninja's `{trip_id}` matches any segment): `GET /trips/duplicates`, `GET /trips/{id}/duplicates`,
  `POST /trips/{id}/duplicates/{other}/dismiss`, `GET /trips/merge/preview`, `POST /trips/merge`,
  `POST /trips/{id}/join` (409 stale preview or pending transfer). `access.merge`, `access.join`.
  OpenAPI + client regenerated.
- **UI**: trip/edit page offers, "Merge…" on the trip page, `/trips/:id/merge` (pick from the
  offers or by title, keep the other instead, what moves / stays behind / who sees it, confirm),
  /review "Possible duplicates".
- **Tests**: `tests/test_trip_merge.py` (FK catalog check for trip/leg/stop references and
  unlinked trip ids; merge integrity incl. route rows byte-identical, photo files served, old
  folder gone, audit, refresh job; join; stale 409; pending transfer), `tests/test_trip_duplicates.py`,
  `tests/permissions/test_trip_merge_api.py` (API + SQL per actor), matrix rows
  `merge_alice_trips`, `join_own_trip_into_family_trip`, `dismiss_duplicate`, `test_trip_access`
  flags; Vitest `trips/MergePage.test.tsx`, ReviewPage duplicates test; e2e step "Duplicates".
- Docs: D-320 (decisions.md, PLAN.md line), permissions.md §6.3 rows + notes + §6.4,
  data-model.md "Merging and joining trips", api.md, phases.md 8.3, frontend-patterns.md.

## Results
- 2026-12-12 in the lane: `./dev test-quick` exit 0 (backend 4204 passed, 35 deselected;
  frontend 452 passed, typecheck clean), `./dev lint` exit 0, `./dev e2e` exit 0 (`ok: true`,
  no unexpected console errors; screenshots `merge-preview.png`, `merged-trip.png`). After the
  quick suite only `MergePage.tsx` changed (unmount before dropping the merged-away trip's
  queries, which an earlier e2e run caught as a 404): its Vitest file, typecheck and lint green.

## Open / for later
- The main dev DB needs `./dev manage migrate` after the merge (trips 0014). 0014 was amended
  once on this branch before merge (lock helper refuses non-mergers); only the lane DB had it.
- Delta review: trips 0014's SECURITY DEFINER `app.merge_trips` / `app.join_trip` (they move other
  people's contributions by design) and `media.store.adopt`.
- Item 35 (transfers): a pending `transfer_offer` for either trip refuses a merge/join (409).
- T37: a merge deletes the other trip's public snapshot row; plain trip deletion doesn't yet.
- Duplicate legs are only pointed out in the preview (both kept). Moved photos aren't counted
  against `photo_limit_per_contributor` (it limits uploads). `for_trip` compares at most 200
  overlapping visible trips.
