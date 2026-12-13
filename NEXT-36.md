# NEXT-36 (item 36, T33 core: request access; lane 2, branch item/36)

Handoff for the orchestrator. Overwrite, don't append.

## Status: done (2026-12-12), awaiting verification

Lane 2: `./dev test-quick` 4303 passed (35 deselected) + frontend 454/454 (66 files);
`./dev lint` clean; `./dev e2e` green (smoke, access.mjs with the real Turnstile test widget,
PWA). A first e2e run failed only because backend files were edited mid-run (runserver reload,
502s); the rerun on the final code passed.

## What was built (D-330; auth.md §7.3–7.6 "As built")

- `/request-access` (server-rendered; `accounts/access_views.py`): Turnstile checked server-side
  (`accounts/turnstile.py`; test secrets answered locally), honeypot, 5 posts/h per address
  (60 on the dev stack), 3/day per email (HMAC), 16 KiB body, one thanks page after ≥ 0.5 s.
  Behind `TRAVEL_REQUEST_ACCESS`: on in dev/lanes, **off in production**; on, production refuses
  test keys, no `SMTP_HOST`, a non-https `TRAVEL_PUBLIC_BASE_URL`; production always refuses
  `IDENTITY_PROVISIONER=stub`. Scope `tracker` still 404s it on the public host (tested).
- Worker (`accounts/tasks.py`, ids only): allowlisted addresses approved as the listing Admin;
  otherwise each active Admin gets an email with only a link (`accounts/notify.py`, `email`
  channel). Approval email to the person.
- Admin API `/api/v1/admin/*` (`accounts/admin_api.py`, browser session only): session
  freshness, requests list/detail/approve/reject, allowlist, accounts + link to person. Every
  decision needs `auth_at` ≤ `REAUTH_MAX_AGE` (403 fixed sentence otherwise).
- `IdentityProvisioner` (`accounts/provisioning.py`): `stub` (audit row `provisioner.stub`) and
  `manual` (approval page lists the Authentik steps). Authentik API provisioner: later item.
- Accounts 0007: `decision_source`, `provisioner`; `form_insert` narrowed; guard (content fixed,
  decided once by the acting user); onboarding marked done for accounts that acked the notice.
- SPA: `/app/admin`, `/app/admin/requests/:id` (Admin menu "Access requests"), first-login
  welcome after the honesty notice (`POST /me/onboarding-done`, `MeOut.person_name`).
- e2e: `e2e/access.mjs` after smoke (`./dev e2e` runs `set_role dev-admin@example.test admin`
  first); `e2e/firstlogin.mjs` clicks the notice and the welcome; `e2e_cleanup` removes
  `e2e-request-…@example.test` requests and their audit rows.

## For the orchestrator / merge

- Touches `core/policy.py` (one new function at the Administration section, beside item 34's
  lane), `core/devcopy.py` (e2e cleanup), `core/bodylimit.py`, `core/exposure.py`, `dev` (e2e).
- Regenerate openapi.json + client after rebasing onto 34 if both changed the API.
- Not done on purpose: the dev → prod copy (`import-from-dev`) still copies dev's access
  requests and allowlist rows (none exist in the real dev DB yet; prune them if any appear).
- `form_returning` (core 0002) can't pass an INSERT … RETURNING (the new row has no xmin yet), so
  the anonymous insert is raw SQL; `audit_returning` has the same limit for non-Admins.

## For item 37 (the rest of T33)

- Web Push: add a `webpush` `Channel` to `notify.CHANNELS` (sends to the account's
  `PushSubscription` rows inside `rls_context(user_id)`), `POST/DELETE /push/subscriptions`,
  VAPID keys in settings/.env, the service worker's push handler (iOS: tap opens the URL;
  Android/desktop: a "Review" action), and `NOTIFY_CHANNELS=email,webpush`. `Message.path` is the
  page to open (`/app/admin/requests/<id>`).
- Invite links/QR: `/invite/<token>` (public prefix already allowed; scope `tracker` 404s it),
  `Invite` model exists (hashed token, expiry, single use; RLS `form_lookup`/`form_mark_used` in
  the `public_form` context); `form_insert` leaves `invite_id` open for it. Admin UI in
  `frontend/src/admin/AdminPage.tsx` (add a section), API `GET/POST /admin/invites`.
- Pending transfer offers in the welcome come with item 35.

## Adam (pending, go-live.md "Request access (later)")

- Resend signup + DNS records, Turnstile widget keys, then `TRAVEL_REQUEST_ACCESS=true` in
  `.env.prod`. Until then he adds family members himself.
