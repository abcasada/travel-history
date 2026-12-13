# NEXT-44b (item 44b, NEXT-44 B1 + B2; lane 2, branch item/44b)

Status: see "Test results". D-390 (renumber at merge if taken).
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

- Targeted backend: companion API, upload tokens, account privacy, companion upload, RLS
  coverage, openapi names: green (see report).
- `./dev android test`: 129 passed (9 new `CompanionApiTest`, 6 new `ShareViewModelTest`).
