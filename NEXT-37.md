# NEXT-37 (item 37: Web Push and invite links/QR; D-370)

Branch `item/37`, lane 2. Status: done; ready to merge.

## What landed

- Backend: `accounts/webpush.py` (the `webpush` channel in `notify.CHANNELS`), `accounts/push_api.py`
  (`GET /push/config`, `POST/DELETE /push/subscriptions`, `POST /push/test`), `accounts/invites.py`
  + `/admin/invites` (GET/POST/DELETE) in `admin_api.py`, `/invite/<token>` in `access_views.py`,
  `vapid_keys` command, `./dev vapid-keys`, settings `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT`,
  `PUSH_SERVICE_HOSTS`, `NOTIFY_CHANNELS` (empty = email, + webpush once a key exists),
  `INVITE_DEFAULT_DAYS`/`INVITE_MAX_DAYS`; compose passes the three env vars.
- Migration **accounts 0008** (`0008_invites_and_push`): invite redemption in the form context
  (`app.invite_redeemed_now`, `form_insert` and `form_mark_used` replaced, `invite_guard`
  trigger, one request per invite), `pushsubscription_endpoint_https`, `invite_hash_is_sha256`,
  `app.release_push_endpoint`. If item 35 also adds an accounts 0008, renumber this one at merge.
- Policy: `policy.can_manage_push_subscriptions` added in core/policy.py's Administration section
  (item 35 touches core.policy: a trivial merge, one function under `can_manage_access`).
- `core/devcopy.py`: e2e cleanup also removes invites named "E2E …" and their audit rows.
- `core/loginwall.py`: `/app/push-sw.js` public (like `sw.js`); `core/logredact.py` redacts
  `inv_…`; `config/gunicorn_logger.py` + Dockerfile `--logger-class` redact it in the access log.
- Frontend: `platform/notifications.ts` (push adapter), `shells/PushEntry.tsx` (menu + Me tab
  control, `PushSync` in App), `public/push-sw.js` (imported via `workbox.importScripts`),
  AdminPage "Invite links" section. OpenAPI + client regenerated.
- e2e: `e2e/access.mjs` adds the invite step; `e2e/pwa.mjs` checks `push-sw.js` and the control.

## For item 35 (transfers), not merged when 37 finished

- To push transfer offers: build a `notify.Message(subject="Travel History: …", body=…,
  path="/app/…")` with no names in the subject (the push shows the subject), and call
  `notify.notify_user(user_id, message)` inside `rls_context(user_id)` from the worker. Push
  reaches any active account that turned notifications on (not only Admins).

## For Adam (go-live.md "Phone notifications", pending)

- `./dev manage vapid_keys` → `VAPID_PRIVATE_KEY=…` into `.env.prod`, `./dev prod deploy`; after
  the scope flip, turn notifications on per device and send a test (docs/pwa.md).
- The main dev checkout has no VAPID key: `./dev vapid-keys` there turns Web Push on in dev.

## Test results (lane 2, 2026-12-13)

- `./dev test-quick`: backend 4637 passed (35 slow deselected); frontend 477 of 478, the one
  failure `TripEditPage.test.tsx` "a point picked without a name gets the offline suggestion"
  (a timing race under load, not touched by this item) passed twice when rerun alone.
- `./dev lint` clean; `tsc` clean.
- `./dev e2e`: exit 0 (smoke ok; access ok with the invite step: invite made, opened, address
  fixed, accepted, approved by the worker as `invite`; PWA ok with `push-sw.js` and the
  notifications control). `e2e_cleanup` removed the invite, both requests and their audit rows.
- New tests: `tests/test_webpush.py` (30), `tests/test_invites.py` (28),
  `tests/permissions/test_push_and_invites.py` (148), devcopy invite cleanup (1);
  Vitest `shells/PushEntry.test.tsx` (8) and 3 new cases in `admin/admin.test.tsx`.

## Merge notes

- Regenerate `openapi.json` and the client after rebasing on item 35 if it changed the API.
- The lane's `.env` has a VAPID key (from `./dev vapid-keys`); main's dev `.env` does not.
