# NEXT-44c (item 44c, NEXT-44 B3; lane 2, branch item/44c)

Status: done. D-430 (renumber at merge if taken).
Footprint: `accounts` (`UploadToken.Scope.IMPORTS`, `has_scope`, migration 0010, devices API
opt-in, companion session `import_limits`, revocation and `deactivate_account` stop imports),
`core.api_auth` (`UploadTokenAuth(scope=…)`, `IMPORT_AUTH`; not `core.policy`), `history`
(models, migration 0017, `uploads.py`, `api.py`), fe:devices (opt-in box, scope sentence),
OpenAPI + client, `android/` (`:core` `ImportTarget`/`UploadTarget`, import API calls, queue kind
`TIMELINE`, texts; `:app` `TimelineImportViewModel`, paired-screen section, picker, result
notification), docs (companion-upload.md, android.md, permissions.md §6.3, api.md,
android-desktop.md §19.1, android-patterns.md, phases.md 9.3, PLAN.md, decisions.md).
Flags: api, migrations (accounts 0010, history 0017: apply in dev at merge).

## What exists now

- `imports` upload-token scope, opt-in at pairing (`POST /upload-tokens {imports: true}`; the
  /devices box is unticked by default). Existing tokens never gain it.
- With it the token works on `POST /uploads`, `GET/DELETE /uploads/{id}`,
  `PUT /uploads/{id}/chunks/{n}`, `POST /uploads/{id}/complete` and `GET /imports/{id}`: its own
  uploads and their batches only, kinds `google_timeline` and `gpx` only; 403 without the
  scope. `GET /companion/session` adds `import_limits`.
- RLS (history 0017): `history_uploadsession` (all commands) and `history_importbatch` (SELECT,
  INSERT) open to the token's own rows while live with the scope; everything else stays closed;
  quota through `app.upload_token_import_bytes()`. Origin policies: only the token inserts in its
  name; a revoked token's session can only be aborted.
- Revoking (devices page or `deactivate_account --revoke-devices`) aborts open import uploads and
  fails batches not yet started; the worker re-checks before starting.
- Android: "Upload a Timeline export" on the paired screen when the session has the scope.

## For later items

- **Policy function:** the scope check lives in the auth class (lane 1 owned `core.policy`). A
  `policy.can_import_with_token(user, token)` wrapper (live token, `imports`, `can_import`) can
  replace `UploadTokenAuth(scope=…)`'s check plus `policy.can_import` once item 38 is merged.
- **GPX from the phone:** the API accepts `gpx`; the app has no button for it.
- **A share target for JSON** (NEXT-45's note) was not added: the brief chose the system picker.

## For Adam

- To try Timeline uploads: Upload devices → add device with "Also allow Timeline uploads"
  ticked → pair; then docs/android.md "Check it on a real phone" step 8.

## Delta review (for the go-live review)

1. The token's context with `imports`: confirm `history_rawfile`, `history_locationpoint`,
   `history_timelinesegment` and other batches stay empty to it (closure test, three scope sets;
   `tests/test_companion_imports.py::test_the_token_reads_only_its_own_uploads_and_batches`).
2. `app.upload_token_import_bytes()` is SECURITY DEFINER: returns only the acting account's
   sum, only to a live token with the scope (`test_the_import_bytes_lookup_…`).
3. Origin guards: a browser can't insert a session or batch in a token's name; a revoked
   token's session can't be completed by anyone (`test_a_revoked_tokens_import_upload_…`).
4. A running import isn't stopped by revocation (documented choice, D-430 (5)); a queued one is.
5. The Android client sends `Timeline.json` as the file name, never the picked name
   (`TimelineUploadTest`), and reads only the picked URI (`TimelineImportViewModelTest`).
6. devcopy: deleting dev upload tokens nulls `upload_token_id` on import sessions and batches
   (nullable FKs, followed by `delete_rows`); nothing to add to `DEV_MADE`.

## Test results (2026-12-13/14, lane 2)

- `./dev test-quick` backend: 4917 passed, 1 failed (`test_the_scopes_are_fixed_and_known` still
  treated `imports` as unknown); fixed, and that file plus the new import and upload-token tests
  then passed (118). Frontend (`./dev test-frontend`): 502 passed, type-check clean.
- `./dev lint`: clean. `./dev e2e`: exit 0.
- `./dev android test`: 143 passed (114 `:core` incl. 10 new `TimelineUploadTest`, 29 `:app`
  incl. 4 new `TimelineImportViewModelTest`); 200 s, peak anon 1,437 MiB. The first run had 5
  failures from the fake server answering import chunks with a photo record; fixed in the fake.
- `./dev android build`: exit 0, 196 s, peak anon 1,728 MiB (cap 2,560). No new dependency, so
  the verification metadata is unchanged.
- Migrations accounts 0010 and history 0017 applied in the lane's dev DB; OpenAPI and the client
  were regenerated.
