# NEXT-32b (item 32b, lane 1, branch item/32b)

Status: done 2026-12-08. `./dev test-quick` exit 0 (4028 backend + 419 frontend passed; a first run hit a one-off timing flake in `test_routing_api.py::test_busy_fallback_answers_503_with_retry_after`, 1-second fallback window under load, passes alone, untouched by 32b), `./dev lint` exit 0, `./dev e2e` exit 0 (smoke ok, PWA ok).

- **What landed (D-290):** `accounts_uploadtoken` (accounts 0006: RLS own-only, `upload` lookup
  context, guard trigger, `app.upload_token()`, `app.upload_token_live()`), media 0005
  (`PhotoUpload.origin` + `upload_token`, new photoupload insert/update policies, restrictive
  `upload_token_scope` on every RLS table, user-directory view closed to tokens),
  `UploadTokenScrubMiddleware` + `UploadTokenAuth` (`travel/core/api_auth.py`), token
  management API `/upload-tokens` (`travel/accounts/devices_api.py`), `/devices` page
  (`frontend/src/pages/UploadDevices.tsx`), guide `docs/companion-upload.md`.
- **For the merge:** any table another lane adds with RLS needs the restrictive policy in its
  own migration (copy `CLOSED` from media 0005: `CREATE POLICY upload_token_scope ON <t> AS
  RESTRICTIVE FOR ALL TO travel_app USING ((SELECT app.upload_token()) IS NULL) WITH CHECK
  (...)`); `tests/permissions/test_rls_coverage.py::test_every_rls_table_is_closed_to_upload_tokens`
  fails until then. Media 0005 depends on every app's latest migration as of 2026-12-07; a
  migration added on main meanwhile (43g) needs no change to the graph, only the policy above if
  it creates an RLS table. Regenerate openapi.json + client after the rebase.
- **BrowserSession CSRF change:** without a session cookie it no longer runs Ninja's CSRF check,
  so bearer writes work outside the test client (also `OidcBearer`). Sessions still need CSRF.
- **For items 44–45 (Android):** pair by scanning `pair_link`
  (`com.adamcasada.travel:/pair?server=<url>&token=upl_…`); store the token in the Keystore;
  flow, retries and errors in docs/companion-upload.md. The token reads **no trips**: the
  share-target trip picker (§19.1 `GET /trips?recent=1`) and Timeline uploads need the OIDC
  sign-in (b: Authentik's native client per auth.md §7.2 (3), plus an `(iss, sub)` → account
  mapping, since Android tokens carry the native provider's issuer) or a newly decided scope
  (`UploadToken.scope` is a CharField ready for `imports`/`trips_read`; a scope change needs the
  RLS openings in a new migration). `PhotoUpload.origin` already has `oidc_bearer`.
- **Open:** none blocking. Adam may want to look at the /devices page in his review batch.
