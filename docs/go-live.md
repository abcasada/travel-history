# Go-live runbook

Work-order item 40d (the go-live slice of T38), decision D-105. This is for Adam: the steps that
make the whole app reachable at `https://travel.adamcasada.com`, behind Authentik with a second
factor. Item 40e carries them out after your "go". Nothing in this file has been done yet. The
tunnel, DNS and Authentik changes are yours, in their dashboards. Request access is built
(item 36) but stays off at go-live: you add family members yourself ("Adding a family member");
["Optional extras after go-live"](#optional-extras-after-go-live) lists what turning it on needs
(email, Web Push, request access, public sharing: each off until you decide). Public trip
pages (item 38) are built and stay off too.

## Before you start

All of these must be true:

- [ ] Item 41a's security review found no blockers (or item 42a fixed them), and you said "go".
- [ ] Authentik with a forced second factor is live at `auth.adamcasada.com`, and the checks
      below pass.
- [ ] You have signed in to production over the SSH port-forward
      ([production guide](production.md#signing-in-before-go-live-g-4)), and item 40c-3 moved
      your Authentik identity onto the copied account: you see your history and trips, and you
      are Admin.
- [ ] Production is healthy: `./dev prod smoke` passes on the server.
- [ ] The rehearsal passes: `./dev golive-smoke local` builds the deployed commit's image, runs
      it with exactly the go-live settings (scope `all`) against a throwaway database on
      127.0.0.1, and checks everything the outside test below checks. Run it from a checkout of
      the deployed commit. It never touches production.
- [ ] Recommended: `AGE_RECIPIENT` is set in `.env.prod`, so production has an encrypted
      backup (`./dev prod backup-now`).

The order below keeps every step safe on its own. While the scope is still `tracker`, pointing
the tunnel at production shows nothing but the two tracker endpoints. The scope flip is the
moment the app appears, and flipping it back is the fastest way out.

## 0. Pre-exposure checks (Claude runs; do them before you say "go")

From the delta review ([2026-12-13](review/2026-12-13-delta.md), "Not done"). Run all three on a
**clean, pushed main checkout of the commit you will deploy**, in this order. Each must pass;
paste a failure to Claude instead of fixing it by hand.

1. **The full test suite:** `./dev test` (backend, then frontend; a long run, stop other stacks
   and lanes first). Expect everything green, not just the quick suite.
2. **The go-live rehearsal:** `./dev golive-smoke local`. Expect `PASS`; it removes its own
   stack afterwards.
3. **Secret scan of the whole history** (the pre-commit hook scans only what is staged):
   `docker run --rm -v "$PWD:$PWD" -w "$PWD" --user "$(id -u):$(id -g)" zricethezav/gitleaks:v8.30.1 git --redact --no-banner --config .gitleaks.toml .`
   Expect "no leaks found". Any finding: stop, don't push or expose anything, tell Claude.

The same review also leaves two notes for item 40e: record the 2026-11-01 to 11-17 dev-server
exposure in the threat model and decisions log (F-5), and settle the second-factor claim
against your real Authentik token (F-4, done in 40c-2).

## 1. Authentik checks

In the Authentik admin interface, check the "Travel History" application and its provider
([auth.md §7.2](design/auth.md) items 1, 2 and 5):

1. **Group binding.** Application → **Policy / Group / User Bindings**: exactly one binding,
   the group `travel-users`. Without it, every Authentik user could sign in. (The app also
   refuses an ID token without `travel-users` in `groups`, D-103, but the binding is the first
   wall.)
2. **Strict redirect URIs.** Provider → **Redirect URIs**, both *strict*:
   - redirect: `https://travel.adamcasada.com/auth/callback`
   - post-logout: `https://travel.adamcasada.com/`

   G-4's temporary `http://localhost:8784/auth/callback` and `http://localhost:8784/` stay
   until step 5 below, then go.
3. **Confidential client, claims in the ID token.** Client type *confidential*, *Include claims
   in id_token* on, issuer mode *per provider*, signing key RS256.
4. **Second factor required.** In the authentication flow the provider uses, an
   **Authenticator Validation** stage with device classes WebAuthn and TOTP and
   *Not configured action* = **Force the user to configure an authenticator**. The app also
   refuses a sign-in whose ID token says a password alone was used (`amr: ["pwd"]`, G-5).
   In the same flow, the **User Login** stage's **Session duration**: `weeks=2` (the default
   `seconds=0` ends Authentik's session when the browser closes). The app sends every session
   back through Authentik once an hour to check the account is still in `travel-users`
   (D-108); with a live Authentik session nobody notices, without one everybody signs in again
   with their second factor every hour.
5. **A refusal test** (2 minutes): sign in at `https://travel.adamcasada.com` after step 4 with
   an Authentik user who is *not* in `travel-users` (a throwaway one). Authentik should refuse
   it; if it lets it through, the app answers "not in the group". Delete that user afterwards.

## 2. Tunnel routes

**Zero Trust → Networks → Tunnels**, the main tunnel every `*.adamcasada.com` site uses
(`~/infra/TUNNELS.md`), **Published application routes**.

### travel.adamcasada.com: edit the existing route

Item 8 made this route for the tracker endpoints only. Edit it, don't add a second one:

| Field | Before (tracker only) | After |
|---|---|---|
| Subdomain / Domain | `travel` / `adamcasada.com` | unchanged |
| Path | `^/api/v1/ingest/(owntracks\|overland)/?$` | **empty** (every path) |
| Service type | `HTTP` | `HTTP` |
| URL | `localhost:8783` | **`localhost:8784`** |

Type the old Path without the backslash, which is only Markdown escaping.

**Additional application settings → HTTP Settings:**

- **Disable Chunked Encoding: ON** (keep it on). The tracker endpoints refuse chunked bodies
  with 411, and the go-live smoke checks that locally.
- **HTTP Host Header:** empty. The app recognises its names by the original Host header.
- Everything else at its default. No Cloudflare Access on this route: Authentik is the login,
  and the phone tracker apps couldn't pass Access.

**What happens to the ingest path rule (D-105): it goes.** Production's `web` serves the two
tracker endpoints itself, with the same code, token checks, size caps and rate limits as the
`ingest` service, so one route for the whole host is enough. The `ingest` service stays stopped
(`./dev prod tracker stop` if it's running), which also frees its 512 MB. Phone setup links and
QR codes keep `https://travel.adamcasada.com`, so phones need no change. If tracking ever needs
its own service again, add a separate route with the path rule to `localhost:8783` and drag it
**above** the travel.* route: the tunnel uses the first route that matches.

### trips.adamcasada.com: add or edit its route

Same values as travel.*: Path empty, `HTTP`, URL `localhost:8784`, Disable Chunked Encoding ON,
HTTP Host Header empty. The app answers every request on trips.* with a permanent redirect
(301) to the same path on `https://travel.adamcasada.com`, except the tracker endpoints, which
it serves directly. If trips.* already has a tracker-only route to 8783 from 2026-11-19, edit it
the same way as travel.*.

### Bookkeeping

In `~/infra/TUNNELS.md`, the travel-history row becomes:
`8784 (production web) | travel-history | ~/apps/travel-history-prod | travel.adamcasada.com, trips.adamcasada.com (redirects) | live <date>`.
You make this edit, or approve it.

Not changed: the firewall, the router, other sites and apps, zone-wide Cloudflare settings.

## 3. DNS records

Saving a route normally creates its record. Under **DNS → Records** there should be exactly
these two for the app, and no A or AAAA records for either name:

| Type | Name | Target | Proxy status | TTL |
|---|---|---|---|---|
| `CNAME` | `travel` | `<main tunnel UUID>.cfargotunnel.com` | Proxied (orange cloud) | Auto |
| `CNAME` | `trips` | `<main tunnel UUID>.cfargotunnel.com` | Proxied (orange cloud) | Auto |

`travel` exists since item 8. The UUID is on the tunnel's overview page (its prefix is in
`~/infra/TUNNELS.md`). If saving says a record already exists, delete that record and save the
route again.

**Check, still before the flip:** `./dev golive-smoke https://travel.adamcasada.com --scope tracker`
from the server. Every path but the tracker endpoints answers 404 (now the app's own 404s, with
its headers), the tracker endpoints refuse a bogus token, and trips.* redirects.

## 4. The scope flip

On the server, in `~/apps/travel-history-prod/.env.prod`:

```
TRAVEL_PUBLIC_SCOPE=all
```

then `./dev prod up` (recreates `web` and `worker` with the deployed image; HSTS, the TLS-proxy
setting and `CF-Connecting-IP` are already forced by `compose.prod.yaml`, and the settings
refuse to start without them) and `./dev prod smoke`.

The app is now public, behind the login wall: anonymous visitors see the landing page with a
"Sign in" link and nothing else.

## 5. Outside checks

1. **The go-live smoke, through Cloudflare:** `./dev golive-smoke https://travel.adamcasada.com`
   on the server (or anywhere with the repository). Paste a throwaway tracker token at the
   prompt, or press Enter to skip the token checks. Expect `PASS`. It checks: the landing page
   and every response's headers (HSTS, CSP, nosniff, X-Frame-Options, Referrer-Policy, COOP),
   the installed app's own `index.html` and `sw.js` included; plain HTTP redirected;
   `/auth/login` sending you to Authentik with state, nonce, PKCE and the canonical callback,
   and a Secure, HttpOnly session cookie; every API operation and private page refusing
   anonymous requests, no API docs or schema even with a Bearer header, and a large anonymous
   form post refused (413); the app's own 404s without a debug page and Cloudflare's managed
   robots.txt; the trips.* redirect, which is not an open one; the tracker endpoints unchanged
   on both names; no token in production's logs.
2. **Sign in from outside:** on your phone with Wi-Fi off, open `https://trips.adamcasada.com`.
   It lands on `https://travel.adamcasada.com`; sign in with your second factor and check your
   trips and history.
3. **Remove G-4's temporary URIs** in Authentik (provider → Redirect URIs): delete
   `http://localhost:8784/auth/callback` and `http://localhost:8784/`. Sign out and in again at
   the public address to confirm.
4. If you made a throwaway tracker token, revoke it on **Location trackers**.

## Adding a family member

Do this once per person, after go-live:

1. **Authentik:** create the user (name, email if known, no password) and add them to the
   group **`travel-users`**. Nothing else: not `travel-admins`, no other app's group unless you
   mean it. To invite them: **Directory → Users → the person → Create recovery link**, and send
   the link privately (it works once). They set a password; the link does not sign them in, so
   their first sign-in below still goes through the second factor. (The brand's recovery flow
   `admin-recovery` only starts from an admin-made link; there is no "Forgot password?" and no
   email. Don't use `ak create_recovery_key` for invitations: it signs the person straight in
   without a second factor.)
2. **First sign-in:** they open `https://travel.adamcasada.com` and choose **Sign in**. Authentik
   makes them set up a second factor (a passkey, or an authenticator app) before letting them
   in. The app creates their account as a **Member** (never Admin; only
   `./dev prod manage set_role` changes that).
3. **Link them to their person.** The trips you typed in list them as a person, and trips
   default to `participants` visibility, so they see nothing until their account is linked to
   that person. In the app: **Access requests** (your account menu) → "Accounts without a
   person", choose the person, **Link** (you sign in again first). Or on the server:
   - `./dev prod manage link_person` lists the accounts and the persons without an account;
   - `./dev prod manage link_person ACCOUNT PERSON` shows what would change (dry run);
   - the same with `--execute` links them (one transaction, written to the audit log).
4. They reload the app and see the trips they were on.

The command refuses a person that already has an account and an account that already has a
person ([auth.md §7.8](design/auth.md)).

## Optional extras after go-live

Four things stay **off** until you turn them on, each on its own. Do them in this order, because
later ones need earlier ones: email (A) is needed by request access (C); push (B) is
independent; public sharing (D) needs only go-live.

Who does what: **Adam** = your accounts, DNS, keys and your phone. **Claude** = anything that is
a command on the server; you can also paste the command yourself. Every secret goes only into
`~/apps/travel-history-prod/.env.prod` (mode 0600) on the server: never into chat, git or a
screenshot. After every `.env.prod` change, run `./dev prod up` (or `./dev prod deploy`) so
`web` and `worker` pick it up.

### A. Email (Resend)

Used for the "new request to join" mail to Admins and later for other notices. Background and
the full DNS table: [auth.md §7.4](design/auth.md). Do not copy values from here: take them
from the Resend dashboard.

1. **Adam, Resend:** sign up at resend.com. Check: you reach the dashboard.
2. **Adam, Resend:** **Domains → Add domain**, `adamcasada.com`, then leave the page open.
   It lists the DNS records to add (usually an MX and a TXT on `send.`, and a DKIM TXT on
   `resend._domainkey`).
3. **Adam, Cloudflare:** **DNS → Records**, add each record exactly as Resend shows it. Cautions:
   - set **Proxy status: DNS only** (grey cloud) on every one;
   - **never add a second SPF record** on a name that has one (two SPF records break both);
     Resend's SPF is on `send.`, so the apex needs no change;
   - the DMARC record `_dmarc` (`v=DMARC1; p=none; rua=mailto:dmarc@adamcasada.com`): if one
     already exists, **edit it**, don't add another; if there is none, add it.
4. **Adam, Resend:** press **Verify DNS records** (it can take a few minutes up to a few hours).
   Check: the domain shows **Verified**.
5. **Adam, Resend:** **API Keys → Create**, permission **Sending access** only, domain
   `adamcasada.com`. Copy the key once.
6. **Adam, server:** in `.env.prod` set
   `SMTP_HOST=smtp.resend.com`, `SMTP_PORT=587`, `SMTP_USER=resend`,
   `SMTP_PASSWORD=<the API key>`, `SMTP_USE_TLS=true`, `SMTP_FROM=noreply@adamcasada.com`.
   Then `./dev prod up`.
7. **Claude or Adam, test email:** `./dev prod manage sendtestemail you@example.com` (your own
   address). Check: it arrives within a minute (look in spam once); in the Resend dashboard
   **Emails** it shows *Delivered*. No error text means Django accepted it; a refusal prints the
   SMTP error class, not the key.

Authentik can use the same SMTP values ([auth.md §7.2 item 7](design/auth.md)); that is set in
Authentik's own settings, not here.

### B. Phone notifications (Web Push)

Built in item 37 (D-370). New requests to join (and transfer offers) can reach your phone as a
notification, beside the email. Production sends email only until it has a VAPID key (the key
the server signs pushes with).

1. **Claude or Adam, generate the key:** on the server, in the main checkout,
   `./dev manage vapid_keys`. It prints one line, `VAPID_PRIVATE_KEY=…`. (`./dev vapid-keys`
   without the underscore is the development one and writes into the dev `.env`: don't use it
   for production.)
2. **Adam, server:** paste that line into `.env.prod`. Keep a copy in your password manager:
   replacing the key later means every device must turn notifications on again. Nothing else
   is needed: `NOTIFY_CHANNELS` stays empty (email plus Web Push once a key exists), and the
   contact the push services see is `TRAVEL_PUBLIC_BASE_URL`.
3. `./dev prod up`.
4. **Adam, phone** (after the scope flip, over HTTPS): Android: open the app in Chrome. iPhone:
   Safari, **Share → Add to Home Screen** first (iOS 16.4 or later), then open it from the
   Home Screen. Sign in, then **Me** tab (desktop: account menu) → **Turn on notifications on
   this device** → **Allow** → **Send a test notification**. Check: the notification
   "Travel History" appears within seconds. Repeat on each device.
5. If the switch isn't offered, the server has no key (step 2/3) or the page isn't HTTPS or
   installed (iPhone).

Notifications carry no names, only "A new request to join" and the page to open (which asks you
to sign in again). They travel through Google's, Apple's, Mozilla's or Microsoft's push service,
encrypted. To turn push off for everyone: remove the line from `.env.prod`, `./dev prod up`.

<a id="request-access-later"></a>

### C. Request access (optional, off by default)

The public "Request access" form (item 36, D-330) is **off** in production
(`TRAVEL_REQUEST_ACCESS=false`). Until you turn it on, nobody can ask; you add people
yourself ([Adding a family member](#adding-a-family-member)). Needs A (email) first.

1. **Adam, Cloudflare:** dashboard → **Turnstile → Add widget**. Name it anything, hostname
   `travel.adamcasada.com`, mode **Managed**. Copy the **site key** and the **secret key**.
   (Not Cloudflare's test keys: they start `1x000…`, and production refuses them.)
2. **Adam, server:** in `.env.prod` set `TURNSTILE_SITE_KEY=<site key>` and
   `TURNSTILE_SECRET_KEY=<secret key>`, `TRAVEL_REQUEST_ACCESS=true`,
   `IDENTITY_PROVISIONER=manual`, and `TRAVEL_PUBLIC_BASE_URL=https://travel.adamcasada.com`.
3. `./dev prod up`. **What production checks at start:** it refuses to start (and the log says
   which) if request access is on and any of these holds: the Turnstile keys are missing or are
   the test keys; `SMTP_HOST` is empty; `TRAVEL_PUBLIC_BASE_URL` doesn't start with `https://`;
   `IDENTITY_PROVISIONER` isn't `manual`. If `./dev prod smoke` fails after the change, run
   `./dev prod logs web` and fix the named setting.
4. **Check:** open `https://travel.adamcasada.com/request-access` in a private window, send a
   request with a second address of yours (the Turnstile box should appear and pass), and
   confirm the "a new request to join" email (and push, if B is done) reaches you. Open the
   link, sign in again, approve; the page then lists the Authentik steps (an invitation for
   that name and address, group `travel-users`). After their first sign-in, link their account
   to their person under **Access requests**.

**Turn it off:** `TRAVEL_REQUEST_ACCESS=false` in `.env.prod`, `./dev prod up`. The form then
answers "not found". Pending requests stay in the database.

**Personal invite links** (item 37) come with the switch: under **Access requests**, **Invite
links** makes a link and QR code for one person (sign in again first); opening it shows the
form filled in, and sending it approves the request as you, once. While the switch is off they
answer "not found".

### D. Public sharing (optional, off by default)

Public trip pages (item 38, D-420; [permissions.md §6.5](design/permissions.md)) are **off**
(`TRAVEL_PUBLIC_SHARING=false`): nobody can share a trip, and `/t/…`, `/u/…` and `/pm/…` answer
404. Only after go-live: it works only with `TRAVEL_PUBLIC_SCOPE=all` (§4), so nothing is
public before then.

1. **Adam, decide the radius** (optional): `TRAVEL_PRIVACY_ZONE_RADIUS_M` in `.env.prod`
   (metres, default 1000; below 200 the server refuses to start). Routes on public pages are cut
   at least this far around every home of everyone on the trip (each zone is moved off the home
   by a secret amount and widened to match, D-450). **Changing it rebuilds every public
   page**: the next `./dev prod deploy` copies the value into the database and regenerates all
   snapshots, so a smaller radius shows more of each route; check a page afterwards.
2. **Server, before turning it on (second delta review N-7 and S-2, item 42d, D-450):**
   - No trip may be stored as public from before D-109 (they would publish themselves without
     anyone's preview once the switch is on). As the owner role:
     `./dev prod psql -c "SELECT id, owner_id, title FROM trips_trip WHERE visibility = 'public';"`
     Expect `(0 rows)`. For any row, decide first; to take them all back to the family:
     `./dev prod psql -c "UPDATE trips_trip SET visibility = 'family', public_mode = '' WHERE visibility = 'public';"`
   - Every home should have a map pin: a home entered as an address only makes no privacy
     zone, so a trip of its person is not published at all (and sharing it is refused) until
     it has one.
     `./dev prod psql -c "SELECT person_id, count(*) FROM history_homeperiod WHERE point IS NULL AND status <> 'rejected' GROUP BY person_id;"`
     Expect `(0 rows)`; otherwise open **Homes** for that person (marked **No map pin**) and
     place the pin.
3. **Adam, server:** `TRAVEL_PUBLIC_SHARING=true` in `.env.prod`, then `./dev prod deploy` (or
   `./dev prod up`).
4. **Check, as the owner:** on one of your trips, **Public sharing** → **Preview** (exactly
   what will be public: names only of people who agreed, routes cut around homes, towns
   instead of places, no times unless you tick them) → **Anyone with the link** → save.
5. **Check, anonymously:** copy the link and open it in a **private window** (or on a phone
   that isn't signed in). Expect the trip with no sign-in, no street addresses, no times, no
   names of people who didn't agree, nothing near home. Search the page for your own street
   name once. The interactive map should show the route ending short of home. Set the trip back
   to **Not public** and reload: it must answer "not found" at once.
6. **Profiles:** **On my public profile** puts a trip on `/u/<your address>` once the profile
   is on in the same section, with a few words and a picture (one of your own photos) if you
   like. Pages ask search engines not to list them unless you tick **Let search engines list my
   profile and its trips** (item 39, D-440; trips shared only by link are never listed). That
   needs a `/robots.txt` that doesn't disallow `/u/`: Cloudflare's managed robots.txt is aimed at
   AI crawlers; check it doesn't disallow search engines.

7. **Optional, the map's tiles (item 46c, D-480):** public pages draw OpenFreeMap's tiles in
   the visitor's browser. If the self-hosted basemap is on ([basemap.md](basemap.md)), you can
   have them use your own tiles too with `TRAVEL_BASEMAP_PUBLIC=true`: that opens `/pm/basemap/…`
   to the internet (no login, rate-limited, only archive and asset files). Leave it off unless
   you want visitors' map views kept off OpenFreeMap; check a trip inside the extract and one
   outside it (the second still uses OpenFreeMap).

**Turn it off:** `TRAVEL_PUBLIC_SHARING=false`, `./dev prod up`: every public page answers 404
at once (snapshots stay and return if you turn it on again; setting one trip back to private
deletes its snapshot).

## Removing someone's access

1. **Authentik:** remove them from `travel-users` (or deactivate the Authentik user). Every new
   sign-in is refused, and their open sessions end by themselves: the app sends each session
   back through Authentik once it is an hour old (D-108), so within the hour they can't read
   anything (every page and every read goes to a sign-in Authentik refuses). A save already
   under way still lands for up to another hour (D-122: the grace, so a form filled in across
   the check isn't lost), and within two hours the session is gone.
2. **Server, to end it now:** `./dev prod manage deactivate_account` lists the accounts with
   their sessions; `./dev prod manage deactivate_account ACCOUNT` shows what changes (dry run);
   the same with `--execute` deactivates the account and deletes its sessions. Their trips and
   history stay; they read nothing, their tracker tokens stop working, and anything shared with
   them stays shared with their person. `--reactivate --execute` lets them in again.

**A lost or stolen phone** (someone who keeps their access): in Authentik, end their sessions
(the user's **Sessions** tab), then `./dev prod manage deactivate_account ACCOUNT --sign-out
--execute` ends the app's sessions on every device at once. They sign in again on their other
devices. The command also lists what the phone may keep without a session: the companion app's
upload tokens (an `upl_` token keeps uploading photos into their trips until it is revoked,
whatever happens to their sessions), tracker tokens and push subscriptions. Revoke the lost
phone's in the web app as that person (or ask them to): **Upload devices** (`/devices`) and
**Location trackers**; or add `--revoke-devices` to the command to revoke all of that
account's tokens and push subscriptions at once (their other devices then pair again). For your own
phone, the same works: `deactivate_account` refuses to deactivate the only Admin, `--sign-out`
doesn't.

## Rollback

Any one of these is enough; fastest first.

1. **Server, seconds: set the scope back.** In `.env.prod`, `TRAVEL_PUBLIC_SCOPE=tracker`, then
   `./dev prod up`. Both names go back to answering 404 for everything but the tracker endpoints,
   whatever the tunnel says.
2. **Server: stop the app.** `./dev prod down` stops the whole stack (the tunnel then answers
   502). The database volume stays.
3. **Dashboard: delete the routes.** Delete the trips.* route and either delete the travel.*
   route or put it back to the tracker-only values (the "Before" column above). Delete the
   `trips` CNAME if it remains.

After a rollback, sessions made while public stay valid until their hourly check with Authentik
or until the user signs out; that is harmless while the app isn't reachable
(`deactivate_account ACCOUNT --sign-out --execute` ends one account's sessions at once). Nothing
else needs undoing.

## What Cloudflare can see

TLS ends at Cloudflare's edge; from there the request travels through the tunnel to
`cloudflared` on the server and over plain HTTP on localhost to the app. So **Cloudflare can see,
in clear text and in transit, everything you and the family send and receive**:

- every page and API response: trips, stops, legs, people, notes, the history map's tiles and
  points, routes;
- every upload, including a Google Timeline export with your whole location history, and the
  trip spreadsheet;
- session cookies (while valid, they are as good as being signed in), the CSRF token, tracker
  device tokens and the phones' location posts;
- visitors' IP addresses, user agents and request times.

It does not see the database, the backups (encrypted with your age key before they leave the
server), Immich, or anything sent over the LAN, the SSH port-forward or the VPN. Authentik at
`auth.adamcasada.com` goes through the same tunnel, so the same applies to sign-in pages.

This is the same trust you already place in Cloudflare for the other sites. Nothing is meant to
be stored there: by default Cloudflare caches only static files by extension (scripts, styles,
images: the app's code and icons, no data), and the tracker endpoints send
`Cache-Control: no-store`. Don't add a "cache everything" rule for these names. Cloudflare's **managed robots.txt** answers
`/robots.txt` at the edge (the app serves none), and the landing page carries `noindex`.

If you'd rather a large Timeline upload not cross Cloudflare, upload it on the LAN: on the
server, `ssh -N -L 8784:127.0.0.1:8784` still reaches the app, but signing in that way needs
G-4's temporary redirect URI back in Authentik for the duration.

## If a check fails

| Symptom | Cause and fix |
|---|---|
| 404 from Cloudflare on `/` after the route change | The Path field still holds the tracker rule, or the scope is still `tracker` (then the 404 carries the app's headers). |
| 502 or error 1033 | The route's URL is wrong (`localhost:8784`), or `web` isn't running (`./dev prod status`). |
| 411 on the token checks | **Disable Chunked Encoding** is off on the route. |
| `/auth/login` answers 503 | The app can't reach Authentik's discovery document: check `OIDC_ISSUER` in `.env.prod` and that `auth.adamcasada.com` answers. |
| Authentik says the redirect URI is invalid | The provider lacks `https://travel.adamcasada.com/auth/callback` (strict), or you used trips.* in the provider instead of travel.*. |
| "not in the group" | The user isn't in `travel-users`, or *Include claims in id_token* is off. |
| Sign-in refused after a password | The flow let a password through without a second factor; fix the Authenticator Validation stage (step 1.4). |
| 403 with a Cloudflare page | A zone security feature (Bot Fight Mode, a WAF rule) challenges the requests; changing it is a zone change, your call. |
| "site can't be found" | The home router remembers a failed lookup for up to 30 minutes (`~/infra/TUNNELS.md`); test on mobile data. |
| Everyone has to sign in again (with the second factor) every hour | Authentik's own session doesn't last: set the User Login stage's Session duration (step 1.4). |
| Every request answers 404, the tracker endpoints too | The route has an HTTP Host Header override: clear it (the app serves only its public names through the tunnel). |

## The go-live smoke test

`scripts/golive-smoke.sh`, as `./dev golive-smoke …`:

| Command | What it does |
|---|---|
| `./dev golive-smoke local` | Builds the production image from this checkout's `HEAD` (`git archive`, as a deploy does; uncommitted changes are left out), runs `db`, `migrate` and `web` with production's compose files and `.env.prod.example`'s settings plus scope `all` and a placeholder `https://` issuer, on `127.0.0.1` only (lane n: port 8805 + 10(n−1); main checkout: 8786), runs every check with the headers cloudflared adds, then removes the stack, its volume, its image and `var/golive-local/`. It waits until `free -m` shows 2,500 MiB available before building. Works in a lane. |
| `./dev golive-smoke local --keep` | The same, but leaves the stack running for manual testing (send `Host: travel.adamcasada.com` and `X-Forwarded-Proto: https`). `--port N` and `--issuer https://…` (a real provider's issuer, for sign-in) are optional. |
| `./dev golive-smoke local-check` / `local-down` | Run the checks again against the kept stack / remove it. |
| `./dev golive-smoke https://travel.adamcasada.com` | The checks through Cloudflare (`--scope tracker` before the flip; `--other HOST` or `--no-other` for the redirecting name, default `trips.adamcasada.com`). |

The local stack is its own compose project (`travel-history-golive`, or
`travel-history-golive-<item>` in a lane) with image tag `golive-local[-<item>]`: never
production's project, database, volumes, `.env.prod` or commit-tagged images. Locally it also
makes a synthetic account and tracker token in the throwaway database, so the accepted-token
checks run too, and a synthetic Member's sessions, to check that a trip can't be made public,
that a session past its hourly Authentik check is signed out and that `deactivate_account`
ends access at once; it checks the container itself (gunicorn, non-root, ports, Django's deploy
checks, the hourly check's setting, and that scope `all` refuses to start without the provider)
and that a loopback Host through the tunnel answers 404. `./dev prod smoke` stays the check of the running production stack;
`./dev prod tracker smoke` the check of the tracker-only `ingest` service.
