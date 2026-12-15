# NEXT-40c-2: production is ready for Adam's first sign-in

Item 40c-2 done 2026-12-15 (main checkout). Production runs commit 25df4c7 with the Authentik
values; the final copy from dev is in (production.md "Final copy, 2026-12-15"). **From now on
Adam enters data only in production.** Nothing is on the internet: the tunnel, DNS, Authentik
and ~/infra were not touched.

## What ran (all exit 0)

- `./dev manage migrate` (dev already at head), `./dev prod deploy` twice (d65ffb9, then
  25df4c7 after the `mail.E001` fix; smoke PASS).
- Discovery and JWKS through `auth.adamcasada.com` from inside prod `web` (both providers);
  `/auth/login` on localhost redirects to Authentik with the G-4 redirect URI.
- `./dev prod import-from-dev` (53 checks identical, 1 raw file verified), `rebuild_territories`
  as a check, `./dev prod smoke` PASS, `./dev prod backup-now` (encrypted).
- `.env.prod`: added `OIDC_EXTRA_ISSUERS` / `OIDC_EXTRA_AUDIENCES` (Android companion provider).
- Code (D-490): `OIDC_EXTRA_ISSUERS` reaches the containers; production requires https extra
  issuers; Django 6.1's `mail.E001` silenced only while `SMTP_HOST` is empty.

## Adam's first sign-in (BLOCKED-ON-USER)

1. From his own computer: `ssh -N -L 8784:127.0.0.1:8784 <user>@<server>` (local port must be
   8784; leave it running).
2. In **Chrome or Firefox** (not Safari: it drops the Secure cookies on plain-HTTP localhost),
   open `http://localhost:8784/` and choose **Sign in**.
3. Authentik asks for his username, password and passkey/TOTP. If he is already signed in to
   Authentik's admin UI in that browser, it may reuse that session (and its `amr`); a private
   window gives a clean sign-in through the app's own flow, which is the better test of G-5.
4. He lands on an **empty** app: that is expected (a new Member account). He tells the
   orchestrator he has signed in. He does not enter data yet.

## What 40c-3 does next (main checkout)

1. `./dev prod manage rebind_identity` (list), then `rebind_identity NEW OLD` (dry run), then
   with `--execute`. OLD is the copied account (id 6, `dev-admin@example.test`, mock issuer).
2. The copied account is a **Member**, not Admin (dev never ran `set_role` for it): after the
   rebind run `./dev prod manage set_role <Adam's Authentik email> admin` (production.md G-3
   now says so).
3. Adam signs in again: he sees his history (batch 33: 193,009 points, 53,438 segments), his
   trip, 8 home periods; he is Admin. Counts unchanged against the table in production.md.
4. `./dev prod import-from-dev` must now refuse (a real `https://` identity).
5. **F-4** (docs/review/2026-11-24-go-live.md): decode his real ID token's claim *names* (no
   values in logs) and confirm `amr` is present with `mfa` or `user`; if so add the
   `OIDC_REQUIRE_AMR`-style production setting, else record "flow only" and the password-only
   negative test in go-live.md step 1.5. Discovery already lists `amr` in `claims_supported`.
6. Confirm the Authentik facts against the deployed 2026.8.5 (end-session logout with
   `id_token_hint`, session duration weeks=2 on the app's login flow).

## Notes

- Production's `import-from-dev` stays possible until the rebind; don't run it again unless
  Adam entered something in dev after the copy (2026-12-15, about 16:33 UTC; he was told to stop).
- Bearer tokens from the companion validate against the web provider's JWKS (same signing key);
  the `(iss, sub)` mapping for companion accounts is still phase 9's open note (40c-1).
