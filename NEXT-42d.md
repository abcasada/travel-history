# NEXT-42d (item 42d, public-sharing fixes from the second delta review)

Lane 1 (`../travel-history-lanes/42d`, branch `item/42d`, web 8800, Vite 5180). D-450 (renumber
at merge if taken). Review: [docs/review/2026-12-14-delta-2.md](docs/review/2026-12-14-delta-2.md),
every finding marked "Fixed in 42d".

## What was built

- **Migration `public` 0004** (builder version 3; reversible, tested 0004 → 0003 → 0004):
  - S-1: `public.public_trip_zone_set` (each home's zone centred up to radius/3 off the home in
    a keyed direction, keyed by its 0.01° cell, widened by radius/3), `public_trip_zones` now
    its union; `public.public_trim_crossings` / `public_crossing_trim(_m)` trim by zone and 10°
    sector (0003's per-trip `public_trim_m` / `public_trim_ends` dropped); helper
    `public.public_keyed_unit`.
  - S-2: `public.public_trip_pinless_homes`; `public_trip_content` returns nothing (not
    published) while it is above 0; preview and status return `unprotected_homes`.
  - S-3: `app.public_queue_stale` defers whenever any row is dirty; `app.public_process_queue`
    leaves one delayed retry (`public.public_defer_retry`, +1 min) when its last batch leaves
    dirty rows.
  - N-1 keyed `public_publicmediafile.id`; N-2/N-5/N-6 in `app.public_guard_trip` (+ photo
    picks cleared in `app.public_trip_changed`); N-3 `app.public_unshare` and
    `public.public_sharing_reader` (preview/status also for the owner); N-4 stops filtered by
    allowed legs.
- **Python:** `policy.can_unshare_trip`, `can_view_trip_sharing` includes the owner;
  `sharing.set_sharing` (owner-only withdraw path, 409 for pinless homes, slug refreshed after
  save); `builder.unshare`; `TripSharingOut.can_withdraw`, `.unprotected_homes`,
  `PublicPreviewOut.unprotected_homes`. OpenAPI + client regenerated.
- **Frontend:** SharingSection (pinless warning, "Take the page down" for a Viewer-owner, the
  new-link hint, "at least N km around pinned homes"); Homes page note + "No map pin" badge.
- **Tests (each failed before its fix):** `tests/test_public_snapshots.py` section 5 (+ N-4 in
  the leg-consent test; trim bounds widened for the moved zones),
  `tests/permissions/test_public_sharing_api.py` section 4, matrix rows
  `describe_alice_public_trip`, `withdraw_alice_public_trip`, Vitest cases in
  `SharingSection.test.tsx` and `HomesPage.test.tsx`. One transactional test (the lock race,
  a second connection).
- **Docs:** D-450, PLAN line, permissions §6.3 (rows + notes), §6.5, §6.6, api.md, data-model,
  threat-model (remaining limit), go-live.md D step 2 (N-7 and S-2 checks; later steps
  renumbered).

## Results (lane 1, 2026-12-14)

- New regression tests: all 15 failed before the fixes (commit b2f5025), pass after.
- `./dev test-quick`: EXIT=0 (backend 5108 passed, 35 deselected; frontend 73 files / 520
  Vitest + tsc). `tests/permissions/test_matrix.py` rerun after its two new rows: 946 passed.
- `./dev lint`: EXIT=0.
- `./dev e2e`: EXIT=0 (smoke incl. the public-sharing block and the anonymous map, access, PWA incl. the production-build map).

## For the merge

- New migration `public` 0004 after 0003 (no other app's migration). If another item adds a
  `public` migration, renumber.
- `core/policy.py`: one function added after `can_share_trip`; `can_view_trip_sharing` changed.
- Regenerate openapi.json and the client after the rebase if anything else changed the API.
- After merging: `./dev up` migrates; post-migrate queues every snapshot for builder v3 (no
  real public trips in dev). The permissions scenario's homes are address-only: sharing tests
  that turn sharing on call `pin_homes()` first.

## Delta-review step (for the orchestrator's checklist)

- Item 42d (D-450, `public` 0004): the moved zones (`public_trip_zone_set`: shift ≤ radius/3,
  radius widened by radius/3, key never readable by `travel_app`/`travel_public`, NULL key
  raises rather than dropping zones), the crossing trims (`public_crossing_trim`: nearest zone
  edge, sector from the moved centre), the pinless rule (builder fails closed; only a count
  leaves the database, through the two core-editor/owner functions), the queue (sweep defers
  on any dirty row; delayed retry at most one waiting), `app.public_unshare` (owner + active
  only; SECURITY DEFINER; only narrows), the rewritten `app.public_guard_trip` (checks on the
  incoming row before its resets; slug made inline with `gen_random_bytes` because it runs as
  the caller), photo-pick clearing on owner change, stops of left-out legs.
