# NEXT-44b (item 44b, NEXT-44 B1 + B2; lane 2, branch item/44b)

Status: done. D-390 (renumber at merge if taken).
Footprint: `accounts` (scopes, `companion_api.py`, migration 0009), `trips` (`companion.py`,
migration 0016, read only), `core.policy` (`can_list_trips_with_token`), `core.db_privileges`
(`APP_READABLE_VIEWS` + `trips_companiontrip`), `config/api.py`, fe:devices (scopes shown),
OpenAPI + client, `android/` (`:core` Companion models, `UploadApi.session/trips`,
`TripPicker`/`TripDates`, `QueuedUpload.tripTitle`; `:app` share screen picker, session check),
docs (companion-upload.md, permissions.md §6.3, api.md, android-desktop.md §19.1,
android-patterns.md, android.md, phases.md 9.3, PLAN.md, decisions.md).
Flags: api, migrations (accounts 0009, trips 0016: apply in dev at merge).

## What exists now

- `UploadToken.scopes` (text[]: `photos` always, `trips_read`); new tokens get both; tokens made
  before accounts 0009 keep `photos` only (re-pair for the list; the /devices page says so).
- `GET /api/v1/companion/session` (any live token) and `GET /api/v1/companion/trips`
  (`trips_read`; 403 without), upload token only.
- View `trips_companiontrip` (four columns; rows only for a live `trips_read` token of the
  acting account, confirmed trips, `app.can_contribute`), SELECT-only for `travel_app`.
- Android: pairing check = session; share screen = radio list of trips, typed number fallback.

## For later items

- **B3 `imports` scope:** add the value to the `uploadtoken_scopes_known` check (new migration),
  a `can_*_with_token` policy, and openings per D-290 (4); every new RLS table keeps the
  `upload_token_scope` policy.
- **Delta review:** the D-290 opening of `trips_trip` to a live token (any scope) still returns
  whole rows (`notes` included) at the SQL level; no endpoint exposes them. Candidate
  hardening: a SECURITY DEFINER lookup of the trip's photo limit instead of the row opening.
- Push for transfer offers is unrelated; nothing here touches it.

## For Adam

- Re-pair the phone (Upload devices → add device → scan) to get the trip list; the old pairing
  keeps uploading by number.
- Real-device steps in docs/android.md (step 2 now checks the list).

## Test results (2026-12-13, lane 2)

- Sent back once: `test_coverage_api.py::test_api_trip_comparison_reads_only_own_history[alice]`
  failed (`no_overlap`) in the full order. Root cause: `build_family` made Alice's point with
  `LocationPointFactory`, whose `ts` is `now - n minutes` (n = every point made so far in the
  session); this item's new tests pushed n past 180, so her point fell before her timeline
  segment (now-3h .. now-1h). Fixed in tests/permissions/conftest.py (points at now-2h).
  Reproduced with the permissions files up to coverage (failed), green after the fix.
- Backend quick suite after the fix, twice in the lane: 4804 passed both runs.
- `./dev test-frontend` (Vitest + type-check): 487 passed.
- New/changed targeted tests: `tests/permissions/test_companion_api.py` (29), upload tokens,
  account privacy (views allowlist), companion upload (token opens only its endpoints), RLS
  coverage, openapi names: green.
- `./dev lint`: clean.
- `./dev e2e`: exit 0 on the second run (the first couldn't reach Chrome's debug port, 9224).
- `./dev android test`: 129 passed (9 new `CompanionApiTest`, 6 new `ShareViewModelTest`).
- `./dev android build`: exit 0 (41 s warm, peak 730 MiB); the run before failed once in
  `:app:packageDebug` right after the test run (no message; peak 1,943 MiB, under the cap), and
  passed unchanged on the retry. No new dependency, verification metadata untouched.
