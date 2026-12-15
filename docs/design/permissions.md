# Permissions and visibility

Moved from PLAN.md §6 on 2026-11-10. Section numbers (§N.M) are kept so references
like "PLAN.md §N" still resolve; the section map in PLAN.md says which file holds each §.

## 6. Permissions and visibility

### 6.1 Principles

- Enforced twice: in the app (`travel.core.policy`, consulted by every endpoint) **and** in PostgreSQL
  with row-level security. Either layer alone must be enough to stop a leak; tests exercise both.
- Fail closed. Every request runs inside a transaction that sets
  `set_config('app.user_id', <id>, true)` (transaction-local). If it is unset, every policy
  evaluates to false.
- The runtime role `travel_app` does not own any table and has `NOBYPASSRLS`. Policy helper
  functions live in schema `app`, are `STABLE SECURITY DEFINER` (owned by `travel_owner`) with a
  pinned `search_path`; this also avoids policy recursion between `trip` and `trip_participant`.
- The Admin is an app role, not a database superuser. The Admin cannot see other users' private
  trips or anyone's raw history; RLS enforces this too.
- "Family" means every active account (Admin, Member, Viewer). The app is single-family by design.

### 6.2 Trip visibility

| Visibility | Who can read the trip and its legs, routes, notes, photos, tags |
|---|---|
| private | the owner only |
| participants | the owner + users whose person is an effective participant (trip-level or any leg) |
| family | every active account |
| public | every active account + anonymous visitors, but anonymous visitors only through the public renderer and only allowlisted fields (§6.5). Set only from the trip's sharing settings by its owner (`PUT /trips/{id}/sharing`, item 38, D-420); creating, bulk edits, sheets and purposes never make a trip public (D-109) |

Default visibility comes from the purpose (Work → private, everything else → participants) and
is configurable per user. Contributions always follow the trip's visibility.

### 6.3 Permission matrix (role × action × object)

Legend: ✅ allowed · ❌ denied · "own" = only rows they authored · "vis" = only if they can see the
object under §6.2. "Participant" means a Member whose person participates in the trip.

| Object / action | Admin | Member — owner | Member — participant | Member — other | Viewer | Anonymous |
|---|---|---|---|---|---|---|
| Trip: read | vis | ✅ | vis | vis | vis | public renderer only |
| Trip: create | ✅ | ✅ | — | ✅ | ❌ | ❌ |
| Trip core: edit title, dates, purpose, cover, visibility, participants, core legs, routes | vis | ✅ | ❌ | ❌ | ❌ | ❌ |
| Trip: delete | ❌ (decision D-17) | ✅ | ❌ | ❌ | ❌ | ❌ |
| Trip visibility: change it so the editor no longer sees the trip | ❌ | ✅ | ❌ | ❌ | ❌ | ❌ |
| Trip sharing settings (public mode, unlisted-link slug, publication status, homes without a map pin) and the public page's preview: read | vis | ✅ | ❌ | ❌ | ❌ (✅ on a trip they own, D-450) | ❌ |
| Trip sharing: make public (unlisted link or listed on the profile; refused while a home of someone on the trip has no map pin, D-450), change the mode, description, new link, pick the public photos, show stops' times (item 39, D-440; turning times off is a core edit); stop sharing (item 38, D-420; confirmed trips; making a public trip non-public through its visibility stays a core edit). The description and link are the owner's in SQL too (D-450) | ❌ | ✅ | ❌ | ❌ | ❌ (Viewer-owners too) | ❌ |
| Take one's own trip's public page down (only that: `PUT /trips/{id}/sharing` `{"mode": "off"}`, `app.public_unshare`; item 42d, D-450) | ❌ (narrows it as a core edit instead) | ✅ | ❌ | ❌ | ✅ on a trip they own (a Member who became a Viewer) | ❌ |
| Trip purpose: set (only the trip owner's own purposes) | vis | ✅ | ❌ | ❌ | ❌ | ❌ |
| Legs, participants (trip-level and per leg), participants' consent: read | vis | ✅ | vis | vis | vis | ❌ |
| Participants: add (only people the editor can see) / remove | vis | ✅ | ❌ | ❌ | ❌ | ❌ |
| Notes, photos, own legs, own tags, own GPS track: add | vis + participant | ✅ | ✅ | ❌ | ❌ | ❌ |
| Contributions: edit / delete (while the author may still contribute, D-89) | own | own | own | ❌ | ❌ | ❌ |
| A leg's route: save a new version (never change one, rule 5; proposals and the drag editor) | as editing the leg | same | own contributed legs | ❌ | ❌ | ❌ |
| Routing proposals (`POST /routing/route`) and their 10-minute cache | own | own | own | own | ❌ | ❌ |
| Contributions of someone no longer on the trip: delete (not edit; Q-16) | ❌ | ✅ | ❌ | ❌ | ❌ | ❌ |
| Photo uploads (item 31, D-220): start one on a trip (then the worker records the photo as its uploader, under the contribution rule) | vis + participant | ✅ | ✅ | ❌ | ❌ | ❌ |
| Photo uploads in progress: status, chunks, complete, abort | own | own | own | own | ❌ | ❌ |
| Photo files (`/media/{id}/thumb`, `/display`; private cache) | vis | ✅ | vis | vis | vis | ❌ (only through the public renderer: `/pm/`, photos the owner picked and their author agreed to, D-420) |
| Trip cover: choose any photo of that trip, or clear it (D-220) | vis | ✅ | ❌ | ❌ | ❌ | ❌ |
| Stops: add / edit / delete (place: own, or already on the trip) | vis | ✅ | ❌ | ❌ | ❌ | ❌ |
| Leg order (every leg, contributed ones included) | vis | ✅ | ❌ | ❌ | ❌ | ❌ |
| Bulk edit (purpose, visibility, participants, own tags) | each trip as the single edit; all or nothing | same | same | same | ❌ | ❌ |
| Which legs *I* was on (own overrides) | own person | own person | own person | ❌ | ❌ | ❌ |
| Who was on a leg (anyone's overrides) | vis (people they can see) | ✅ (people they can see) | ❌ | ❌ | ❌ | ❌ |
| Public consent for my name/notes/photos/legs | own | own | own | ❌ | own | ❌ |
| Raw history (points and their map roll-up, segments, imports and imported flight records, coverage; also the history map's tiles and coverage strip) | own only | own only | own only | own only | ❌ (no imports) | ❌ |
| Daily coverage and the bake-off page (`/history/bakeoff`, its day detail and Recompute; item 12) | own only | own only | own only | own only | own only (empty: no raw history) | ❌ |
| The bake-off's trip comparison (`GET /history/bakeoff/trips`: trip detection run on Google's history and on self-hosted tracking, read-only; item 22, D-250) | own only | own only | own only | own only | own only (empty: no raw history) | ❌ |
| Trip spreadsheet imports: parsed tabs, key links, preview / commit / discard (§28.10); a key stands only for the importer's own trip | own only | own only | own only | own only | ❌ (no imports) | ❌ |
| Flight grouping and trip candidates (`flight_link`, `POST /flights/group`, confirm / split / reject a candidate; candidates are private until confirmed; D-123) | own only | own only | ❌ | ❌ | ❌ (no imports) | ❌ |
| Trip candidates of every kind (detected, flights, merged): read, and the review queue (`/review/candidates`, confirm (locks), reject, split, `/review/merge`, `POST /review/detect`; item 18, D-200). A candidate is its owner's alone until confirmed **whatever its visibility** (others: 404; RLS hides it, legs, stops and participants too) | own only (never others', even shared ones) | own only | ❌ (even when added as a participant) | ❌ | ❌ (403: no raw history) | ❌ |
| Trip detection evidence (`trip_detection`: counts and distances from the owner's history; kept after confirmation) | own only | own only | ❌ | ❌ | ❌ | ❌ |
| Trip detection settings (`GET`/`PUT /review/settings`, the `trip_detection` preference; saving queues detection) and adding a detected candidate to the confirmed trip it was suggested for (`POST /review/candidates/{id}/attach`: the candidate is the caller's own, the trip one of their own listed in its `suggested_for` that they may edit; item 22, D-250) | own only | own only | ❌ | ❌ | ❌ (403: no raw history; attach 404) | ❌ |
| Review flags ("source changed", rule 7): list and resolve (`/review/flags`; D-200) | own trips only (RLS would allow trips they may edit; the policy keeps them the owner's) | own trips | ❌ | ❌ | ❌ (403) | ❌ |
| Apply a flagged trip sheet's version (`GET /review/flags/{id}/sheet`, `POST …/apply-sheet`; item 43g, D-280): may edit the trip's core *and* the sheet is theirs (`policy.can_apply_sheet_version`) | own trips only (others' sheets are hidden by RLS: 404) | own trips | ❌ (404) | ❌ (404) | ❌ (403) | ❌ |
| Home periods (list, suggestions, validation, create for a person they manage, edit, confirm, reject, delete, run detection; item 15, D-160). Others' family-shared periods: read-only, listed with `include_shared`, without `evidence` | own; family-shared ones read-only | own; shared read-only | — | own; shared read-only | shared read-only (no writes, no detection) | ❌ |
| Territory statistics (`GET /stats/territories`, `/shapes`; item 28, D-180): a person's rows | vis (rows of trips they can see; the person visible to them) | ✅ | vis | vis | vis | ❌ (never public) |
| Territory statistics: write the cache (only the refresh, as the trip's owner) | ❌ (refreshed as the owner) | ✅ own trips | ❌ | ❌ | ❌ | ❌ |
| Distance and flight statistics (`GET /stats/distances`, `/stats/flights`; item 29, D-210): a person's legs | vis (legs of confirmed trips they can see; the person visible to them) | ✅ | vis | vis | vis | ❌ (never public) |
| Tags (definitions; `GET /tags` lists own; purposes likewise own) | own | own | own | own | ❌ | ❌ |
| Purpose rows readable (SQL: own, or used by a trip `app.can_view_trip` allows; another user's candidate keeps its purpose private, core 0005, D-410) | vis | ✅ | vis | vis | vis | ❌ |
| Person: create | ✅ | ✅ | ✅ | ✅ | ❌ | ❌ |
| Own account: link to a new person it creates ("Add me", once) | ✅ | ✅ | ✅ | ✅ | ❌ | ❌ |
| Account: link to an existing person | ✅ (`/app/admin`, `PUT /admin/users/{id}/person`, fresh sign-in, item 36; or the server's `link_person`, D-104) | only a person they manage (no API) | same | same | ❌ | ❌ |
| Person: edit (name, nickname, visibility; the nickname is in-app only, never in a public snapshot, item 47) | ✅ | managing user | managing user | managing user | ❌ | ❌ |
| Vehicle: read | vis (not hidden, or managing) | managing or not hidden | same | same | not hidden | ❌ |
| Vehicle: use on own legs | any visible | any visible | any visible | any visible | ❌ | ❌ |
| A leg's vehicle: read (shown as none if the reader can't see the vehicle) | same as Vehicle: read | same | same | same | same | ❌ |
| Vehicle: create, rental quick-add (item 23) | ✅ | ✅ | ✅ | ✅ | ❌ | ❌ |
| Vehicle: edit / ownership history / merge (merge: both vehicles; owners only people the editor can see) | if visible | managing user | managing user | managing user | ❌ | ❌ |
| Vehicle: delete (only while no leg names it, every role; item 23) | ❌ unless managing | managing user | managing user | managing user | ❌ | ❌ |
| Vehicle plate / VIN: read | ❌ unless managing | managing user | managing user | managing user | ❌ | ❌ |
| "Is it this one?": plate-ending check (yes/no per visible vehicle, 20 guesses a day; item 23) | visible vehicles | visible vehicles | visible vehicles | visible vehicles | ❌ | ❌ |
| Account: email, OIDC issuer/subject, role (the `user` row) | ✅ | own | own | own | own | ❌ |
| Account: display name, linked person, active flag (directory, D-76) | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ |
| Account: deactivate / reactivate (no API yet; the server's `deactivate_account`, D-108) | ✅ (others only) | ❌ | ❌ | ❌ | ❌ | ❌ |
| Device tokens: list own | own | own | own | own | own (inert, see notes) | ❌ |
| Device tokens: create / revoke own | own | own | own | own | ❌ | ❌ |
| Upload tokens (companion, D-290): list own | own | own | own | own | own (inert) | ❌ |
| Upload tokens: create / revoke own (never deleted) | own | own | own | own | ❌ | ❌ |
| Push subscriptions, integrations, preferences | own | own | own | own | own (prefs, push) | ❌ |
| Push subscriptions: take over this browser's endpoint from another account (presenting the endpoint, item 37) | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ |
| Tracker ingestion (write points) | — | — | — | — | — | device token only: into its owner's history, while the token is live and the owner an active Admin/Member |
| Photos: upload with an upload token (start, chunks, complete, status, abort) | — | — | — | — | — | upload token only: its own uploads, to trips its owner may add photos to (owner or participant, active Admin/Member), while the token is live; nothing else readable or writable |
| Companion: the token's own session (prefix, name, scopes, photo limits; item 44b, D-390) | — | — | — | — | — | upload token only, while live (any scope); browser sessions and OIDC bearers 401 |
| Companion: trip picker list (id, title, dates of confirmed trips its owner may add photos to; ≤ 50) | — | — | — | — | — | upload token with `trips_read` only, while live; through the view `trips_companiontrip` (empty to every other context); a token without the scope 403, revoked or another account's sees nothing of this account |
| Companion: Timeline/GPX import uploads with an upload token (start, chunks, complete, status, abort; its imports' status; item 44c, D-430) | — | — | — | — | — | upload token with `imports` (opt-in at pairing) only, while live and its owner is an active Admin/Member: its own import uploads and the batches they made, into its owner's history; kinds `google_timeline` and `gpx` only; no raw file, point, segment or other batch readable; a token without the scope 403, revoked 401, another account's 404 |
| Access requests, allowlist, invites, roles (approve / reject / allowlist add / invite create / account link need a sign-in ≤ 5 min old; a decision is final and the deciding Admin's own; items 36, 37) | ✅ | ❌ | ❌ | ❌ | ❌ | submit request only (`/request-access` while on; a bare pending row); with an open invite link, redeem it once (`/invite/<token>`: marks it used and stores the request naming it) |
| Transfer offers: offer a trip (one or many as a batch; only confirmed trips; to an active Admin or Member other than oneself), withdraw it while pending (item 35, D-360) | own trips only (never another's: D-17) | ✅ own | ❌ | ❌ | own trips (frozen since D-300: the one change left to them) | ❌ |
| Transfer offers: offer a vehicle, withdraw it | the vehicles they manage (not as Admin) | managing user | managing user | managing user | managing user | ❌ |
| Transfer offers: receive, accept / decline (accept: one transaction, audited; the owner and purpose change, nothing else) | own (offers to them) | own | own | own | decline only (Viewers receive nothing) | ❌ |
| Transfer offers: read | made by or to them | same | same | same | same | ❌ |
| Trip owner: change directly, without an offer (one trip or many at once, to an active Admin or Member, the Admin themself included; what an accepted offer does; audited `trip_reassign`; item 47, D-500, Adam's request) | ✅ confirmed trips they see (vis) | ❌ (offer instead) | ❌ | ❌ | ❌ | ❌ (the server's `manage reassign_trips`, owner role, does the same) |
| Public profile (`GET/PUT /public-profile`: address, name, on/off; item 38; bio, picture (one of one's own photos), search-engine indexing opt-in; item 39, D-440) | own | own | own | own | own | read if enabled (`/u/<profile>`: its listed trips, bio and picture; indexed only if opted in) |
| Merge duplicate trips (two confirmed trips of **one owner**; everything moves to the survivor, the other is deleted; item 34, D-320) | if can edit both | if owner of both (survivor and other) | ❌ | ❌ | ❌ | ❌ |
| Join an existing trip ("join existing trip": move one's own confirmed trip into someone else's confirmed trip one is on, as one's contributions; never into a public trip from a non-public one, D-109; item 34) | own trip into a trip they're on (vis + participant) | — (that's a merge) | ✅ own trip into this one | ❌ | ❌ | ❌ |
| Possible duplicates: the offers (`GET /trips/duplicates`, `GET /trips/{id}/duplicates`) and "not the same trip" (own dismissals) | vis | vis | vis | vis | ❌ (403) | ❌ |

Notes:
- A *core* leg is one created by the owner or the Admin (`is_contribution = false`). A
  contributor's leg (`is_contribution = true`) is edited only by its author.
- Viewers are read-only. To contribute, a user must be a Member (Open question Q-6). That holds
  on a trip a Viewer owns too (one made as a Member before being made a Viewer; D-300): the
  "Member — owner" column needs a Member, and a Viewer-owner edits, deletes and re-covers
  nothing, nor deletes a removed participant's contributions, until they are a Member again or
  the trip is transferred (item 35). The Admin still edits it (vis).
- Imported flights (work-order item 10, D-88): `flight_record` rows are raw history. Policy
  `own_all` (flights migration 0002): read/update/delete only by the owner (`app.is_family()`),
  write checks need `app.can_create()` (Admin/Member). The matrix adds `view_alice_flight`,
  `edit_alice_flight`, `delete_alice_flight` (alice only) and `import_own_flight` (Admin and
  Members); `tests/permissions/test_flights_api.py` checks `GET /flights/records` for every actor
  (Admin sees none of alice's) and `GET /reference/datasets` (every signed-in family member).
  `flights_import` runs as `travel_app` in the user's context, never as the owner role.
- History map (milestone 2.3): the point/segment tiles and coverage strip are reads of raw
  history, not a new action. RLS alone limits them to the caller's rows (the builders never
  filter by owner); `tests/permissions/test_history_tiles.py` checks every actor through the API
  and by calling the builders as `travel_app` under each RLS context, with another user's points
  in the same aggregated cell. A Viewer gets empty tiles (Viewers have no raw history).
- Daily coverage (item 12, D-140): `history_coveragereport` keeps its own-only policy; the API
  checks `policy.can_access_raw_history` and filters by owner too. The nightly job and
  `coverage_backfill` act as each Admin and Member in turn (D-87); a Viewer gets an empty page.
  `tests/permissions/test_coverage_api.py` checks every actor through the API (list, day detail,
  Recompute touches only the caller's rows) and as `travel_app` (rows own only; another user's
  rows can't be inserted, changed or deleted; computing with another user's id writes nothing),
  and that `travel_public` has no access (never in public snapshots).
  Aggregated cells are summed from `history_pointrollup` (work-order item 5a), which is raw
  history too: owner column, `own_all` policy for every command (`owner = app.user_id()` and the
  family check), written only by triggers on the points as the caller. The same test file checks,
  as `travel_app`, that each actor reads only their own roll-up rows and cells (whole history and
  date windows, every zoom band), and that one user can't insert, change or delete another's.
- Request access (work-order item 36, D-330; auth.md §7.3):
  - The anonymous form writes in the `public_form` context: it may read the allowlist (to queue
    an allowlisted address) and insert one bare pending request (accounts 0007's `form_insert`:
    no signed-in user, no decision, provisioner or identity), and read back only rows of its own
    transaction (`form_returning`; the insert itself is a plain INSERT, because that policy can't
    pass a row before it is stored).
  - Requests, the allowlist and invites stay the Admin's (`admin_all`). A guard trigger makes a
    request's content fixed and its decision final: it leaves `pending` once, with `decided_by`
    the acting user, `decided_at` and `decision_source`; nothing about a decision changes later
    (the owner role is exempt). The worker approves an allowlisted address as the Admin who
    listed it and notifies each Admin in their own context, so no new RLS context exists.
  - The API (`travel.accounts.admin_api`) asks `policy.can_manage_access` (others 403) and, for
    every decision, a session sign-in at most `REAUTH_MAX_AGE` old; it accepts a browser session
    only. Linking an account asks `policy.can_link_account_to_person` (the Admin, an account
    without a person, a visible person without an account).
  - Tests: `tests/permissions/test_access_requests.py` (SQL per actor with the policy layer:
    read, approve, reject, approving in another's name, editing content, delete, allowlist read /
    add / remove, linking another's account; the form context's inserts and reads; final
    decisions; the API per actor for every endpoint; fresh sign-in, GET, CSRF and bearer
    refusals) and `tests/test_request_access.py`.
- Invite links and Web Push (work-order item 37, D-370; auth.md §7.3, §7.5):
  - Invites stay the Admin's (`admin_all`). The form context may read invites and mark an open
    one used: accounts 0008's `form_mark_used` passes only an unused, unexpired invite and only
    `used_at = now()`, and a guard trigger lets that context change nothing else; a used invite
    stays used and an invite's token hash, author and creation time never change (the owner role
    is exempt). The form's insert may name an invite only if this transaction marked it used
    (`app.invite_redeemed_now`: `used_at = now()`); a partial unique index allows one request per
    invite. The worker approves a redeemed request as the invite's author (still an Admin, the
    invite still theirs), otherwise it notifies the Admins as for any request.
  - Push subscriptions stay each account's own (`own_all`, the Admin included). One SECURITY
    DEFINER function, `app.release_push_endpoint(endpoint)`, deletes other accounts' rows for an
    endpoint the caller presents, for an active account outside any system or upload-token
    context: a browser's endpoint is an unguessable capability URL, so presenting it proves the
    caller holds that browser, and the previous account's notifications stop reaching it.
  - The API: `/push/*` for every active account on its own rows
    (`policy.can_manage_push_subscriptions`; an endpoint must be https at a known push service);
    `/admin/invites` for the Admin (`policy.can_manage_access`), a fresh sign-in to create one.
  - Tests: `tests/permissions/test_push_and_invites.py` (SQL per actor with the policy layer:
    own subscriptions, another's, taking over an endpoint, invites read / create / revoke / mark
    used; system contexts can't release; the API per actor for every push and invite endpoint),
    `tests/test_invites.py` (the form context's invite rules, single use, expiry, revocation, the
    worker) and `tests/test_webpush.py`.
- Companion upload tokens (work-order item 32b, D-290; [companion-upload.md](../companion-upload.md)):
  - Item 7's rules for the token itself: own only (not even the Admin sees another's), shown
    once, SHA-256 stored, revocation final, identity fixed (accounts migration 0006). No DELETE
    policy: uploads keep a reference to the token that started them.
  - The API takes the token on the five photo-upload endpoints only, for that token's uploads;
    a trip it can't add photos to is 404 for it, every other route 401 (with `imports`, also
    the import uploads, below).
  - A token request runs as its owner with `app.upload_token_id` set. A restrictive policy
    (`upload_token_scope`) on every table with row-level security closes that context; per
    command it opens, while the token is live, only the account's own row (read), the token's
    own row (read, update), its own uploads and the account's own photos (read). The family
    directory view returns nothing to it. A revoked token, or an inactive or Viewer account's,
    sees nothing. **Trips are closed to it too** since trips 0017 (D-410; D-290 had opened
    whole rows, `notes` included, of the trips it may add photos to): the upload check asks
    `app.can_contribute` and reads the one number it needs through the SECURITY DEFINER
    `app.upload_token_photo_limit(trip)` (NULL unless the token is live, has `photos` and its
    account may add photos to the trip; NULL to every other context).
  - `media_photoupload`: a browser or bearer request can't start an upload in a token's name;
    a revoked token's upload can be failed or aborted, never marked done.
  - Scopes (item 44b, D-390): `scopes` is a fixed set, `photos` always, `trips_read` on tokens
    made since accounts 0009 (older ones re-pair). `trips_read` opens only the view
    `trips_companiontrip` (trips 0016: id, title, dates; confirmed trips, `app.can_contribute`,
    `app.upload_token_has_scope`), owner-owned and SELECT-only for the app role; no table
    policy changes. `GET /companion/session` and `GET /companion/trips` take the upload token
    only. Tests: `tests/permissions/test_companion_api.py` (every actor; live, photos-only,
    revoked, another account's and no token; API and the view as `travel_app`; candidates,
    order, cap, a trip transferred away) and the closure test for both scope sets.
  - Imports (item 44c, D-430): `imports` is opt-in at pairing (`POST /upload-tokens`
    `{imports: true}`, accounts 0010); the import-upload endpoints and `GET /imports/{id}` take
    a token with it (`IMPORT_AUTH`; 403 without), for its own uploads and their batches only, and
    only the kinds `google_timeline` and `gpx`. History 0017 replaces the closed policy on
    `history_uploadsession` (all commands) and `history_importbatch` (SELECT, INSERT) with
    openings for rows whose `upload_token_id` is the request's token, while it is live and has
    the scope; raw files, points, segments and every other table stay closed, and the quota
    check reads one number through the SECURITY DEFINER `app.upload_token_import_bytes()` (NULL
    to every other context). Restrictive origin policies (every context): an upload session or
    batch is inserted in a token's name only by that token, and a token's session is updated
    (other than to `aborted`) only while the token is live. Revocation aborts its open import
    uploads and fails its imports not yet started (the worker checks again); a running import
    finishes. The worker imports as the owner, exactly as for a browser upload. Tests:
    `tests/test_companion_imports.py` (the flow from a SYNTHETIC export against a browser upload,
    duplicate, kinds, quota, own uploads only, another account's token, no scope, revoked,
    revocation mid-upload and before the import starts) and the `test_upload_tokens.py` section
    3 (SQL as `travel_app`: own sessions and batches only, insert in its own name only, revoked,
    Viewer and inactive, the bytes lookup), plus the closure test for all three scope sets.
  - Tests: `tests/permissions/test_upload_tokens.py` (matrix rows for viewing, creating,
    revoking and deleting tokens; the API for every actor; every RLS table empty to a token;
    trips, account, photos and uploads it reads; writes refused; revoked, inactive, Viewer and
    removed-participant cases), `tests/permissions/test_rls_coverage.py` (every RLS table carries
    the scope policy), `tests/test_companion_upload.py` (the flow without session or CSRF,
    every other route 401, revocation mid-upload and during processing, rate limits, body
    limit, nothing logged or stored in clear).
- Device tokens and tracker ingestion (work-order item 7, D-82; [tracking.md](tracking.md) §9.1):
  - Nobody sees another user's tokens, not even the Admin. A token is shown once, at creation;
    only its SHA-256 is stored. Revoking is final (a trigger refuses un-revoking and any change
    to a token's owner, hash, prefix, kind or creation time).
  - A tracker request acts as the token's owner. Points go only into that owner's history: RLS
    requires `owner = app.user_id()`, and a point that names a device needs that owner's
    unrevoked token (history migration 0009). Every point INSERT now needs an Admin or Member:
    Viewers have no raw history, so a Viewer's leftover token (from when they were a Member) is
    refused, can be listed, and can't be revoked until they are a Member again.
  - Tests: `tests/permissions/test_device_tokens.py` (API for every actor, setup links, the
    `ingest` context, the token guard, cross-user writes as `travel_app`), the matrix rows
    `create_own_token`, `revoke_alice_token`, `unrevoke_alice_token`, `insert_own_point`,
    `ingest_with_alice_token`, `ingest_with_alice_revoked_token` (the matrix is now 71 actions ×
    7 actors), and the endpoint tests in `tests/test_tracking_ingest.py` (token of A never
    writes to B, revoked, Viewer, inactive).
- Accounts (D-72, D-76): a deactivated account reads nothing, not even its own row (D-53). Other
  users' accounts are read only through the `accounts_userdirectory` view, never the `user` table.
- Sign-in and the server's account commands (work-order item 40c-1, D-103, D-104; auth.md §7.1,
  §7.8). No account exists, and none is found, for an ID token outside the `travel-users` group or
  one whose `amr` shows no second factor (G-5). `set_role`, `link_person` and `rebind_identity`
  run only as the owner role (`./dev prod manage`), outside every app role in this matrix; as
  `travel_app` they refuse, and their statements fail on their own even with the Admin's
  context: the guard trigger lets identity fields change only in the sign-in (`auth`) context and
  person links only to a person the account manages (or by the Admin), and `accounts_user` has
  no DELETE policy. Tests: `tests/permissions/test_account_commands.py` (as `travel_app` after
  each command: the kept account's rows, the moved identity, the sessions, the trips a linked
  person is on; every refusal leaves the database unchanged) and `tests/test_authentik.py`.
- Ending access (work-order item 42a, D-108, D-122; auth.md §7.7, §7.8). Removing someone from
  `travel-users` ends their access by itself: production sends every browser session back
  through Authentik once it is an hour old (`OIDC_SESSION_RECHECK_SECONDS`), so reads end within
  the hour; writes still land for a grace of the interval (at most an hour, so a save isn't lost
  to the check) and end within two hours. The callback checks the group again, and a refused
  sign-in ends the browser's session at once (tests: `tests/test_session_recheck.py`); bearer
  tokens are checked for the group on every request. `deactivate_account` (owner role, like
  `set_role`) ends it at once: the account is deactivated (it reads nothing, D-53; its tracker
  tokens are refused) and its sessions deleted; it refuses the only active Admin. In the app
  only the Admin may change another account's active flag (the guard trigger; matrix row
  `deactivate_alice`, `policy.can_deactivate_account`; no endpoint yet). Tests:
  `tests/permissions/test_account_commands.py` (the command and its statements as `travel_app`,
  what a deactivated account and its old sessions see), `tests/test_authentik.py` (the hourly
  check, a refused sign-in, bearer tokens outside the group), and the matrix (now 109 actions ×
  7 actors).
- No public trips before T37 (work-order item 42a, D-109): `visibility: public` answered 422 on
  create, edit and bulk edit. Since item 38 (D-420) a trip becomes public only through its
  sharing settings: create and bulk edit still answer 422 for every caller, a plain edit
  answers 422 to its editors (403 first to everyone else) unless the trip is public already,
  and the trips services refuse it on every other path. Tests: the `make_trip_public` and
  `bulk_make_public` rows of `test_trips_api.py` and `test_trips_api_rest.py`, plus the
  stored-public and purpose-default cases.
- Public sharing (work-order item 38, D-420; §6.5, §6.6):
  - **Who:** `policy.can_share_trip` (the trip's owner, an Admin or Member, confirmed trips)
    turns sharing on or off, changes its mode and description, makes a new link and picks the
    public photos; `policy.can_view_trip_sharing` (core editors: the Admin reads, doesn't
    change) reads the settings, the status and the preview; `access.share` joins the trip's
    permissions block; `policy.can_manage_public_profile` (every active account) for one's own
    profile row (own-only RLS, core 0002).
  - **SQL** (`public` 0002): `app.public_guard_trip` refuses anyone but the owner (Admin or
    Member) making a trip public or changing its public mode, the Admin included; a transfer
    makes a public trip `family` with a new slug. `app.public_preview` / `app.public_status`
    refuse whoever `app.can_edit_trip_core` refuses; `app.set_public_photos` the owner only.
    `app.public_guard_participant_insert`: a participant row inserted with consent needs the
    participant's managing user (core 0002 already guarded updates).
    `app.public_guard_media_selected`: only the trip's owner picks a photo (`public_selected`);
    its author still decides its consent. `travel_app` has no privilege on any `public_*`
    table; the builder's helpers are executable by the owner role only.
  - Tests: `tests/permissions/test_public_sharing_api.py` (every endpoint per actor; the guards
    and functions as `travel_app`; `travel_app` can't read or write any `public_*` table;
    `travel_public` selects the three snapshot tables and nothing else, and has no `app`
    schema), `tests/test_public_snapshots.py` (sentinel leaks, privacy zones, consent, rebuilds
    and withdrawals), `tests/test_public_pages.py` (exposure, headers, cookies, rate limits, the
    renderer's role), `tests/permissions/test_trip_access.py` (`share`), and the matrix rows
    `share_alice_family_trip`, `preview_alice_family_trip`, `pick_alice_family_public_photos`,
    `edit_own_public_profile` (now 132 actions × 7 actors).
- Public sharing polish (work-order item 39, D-440; §6.5):
  - **Who:** `policy.can_share_trip` also turns stops' times on (`PUT /trips/{id}/sharing`
    `show_times`); `policy.can_manage_public_profile` edits one's own bio, picture and indexing;
    `policy.can_use_as_avatar` (one's own processed local photo) decides the picture.
  - **SQL** (`public` 0003): `app.public_guard_trip_times` refuses anyone but the trip's owner
    (an Admin or Member) turning `public_show_times` on (anyone who may edit the trip may turn
    it off); `app.public_guard_profile_avatar` refuses a picture that isn't a processed local
    photo its user wrote (under the caller's RLS); the builder publishes the picture only while
    that still holds, and rebuilds the profile when the photo changes hands or is deleted.
  - Tests: `tests/permissions/test_public_sharing_api.py` (`times` per actor; bio, picture and
    indexing per actor; someone else's, an unprocessed or an unseen photo refused; the two
    guards per actor as `travel_app`), the matrix row `show_times_on_alice_public_trip` (now
    133 actions × 7 actors), `tests/test_public_snapshots.py` (leaks: bio, the picture's
    metadata, times while off, the map data; trims; the picture follows its photo),
    `tests/test_public_pages.py` (map script and CSP, map data, indexing).
- Public sharing fixes (work-order item 42d, second delta review, D-450; §6.5, §6.6):
  - **Who:** `policy.can_unshare_trip` (the trip's owner, any role, active) turns its sharing
    off and only that; `policy.can_view_trip_sharing` is now the core editors or the owner, so
    a Viewer-owner sees the section and its "Take the page down" button. Turning sharing on is
    refused (409) while a home of anyone on the trip has no map pin.
  - **SQL** (`public` 0004): `app.public_unshare(trip)` checks `owner_id = app.user_id()` and
    an active account; `app.public_preview` / `app.public_status` also answer the owner;
    `app.public_guard_trip` refuses anyone but the owner (an Admin or Member) changing
    `public_description` or `public_slug` (the Admin's core-edit RLS included), resets times,
    description, link and visibility on every owner change (the photo picks are cleared after
    the write), and makes a new link when sharing is turned on again or a listed trip becomes
    unlisted.
  - Tests: `tests/permissions/test_public_sharing_api.py` (withdraw per actor through the API
    and `app.public_unshare`, a Viewer-owner can only withdraw, description and link per actor
    as `travel_app`, new links, the pinless refusal), the matrix rows
    `describe_alice_public_trip` and `withdraw_alice_public_trip` (now 135 actions × 7
    actors), `tests/test_public_snapshots.py` (crossings cut alike, shifted zones, pinless
    homes, the lost job and the lock race, keyed photo ids, transfer reset, new links, stops of
    left-out legs).
- Trips API (work-order item 6, D-81; endpoints in [api.md](api.md) §17):
  - Every endpoint asks `travel.core.policy` and runs under RLS. A trip the caller can't see
    answers **404** (its existence isn't revealed), a visible trip they may not change **403**,
    a signed-out or deactivated caller **401**. A hidden or missing reference (person, purpose,
    vehicle) gets the same answer as a nonexistent one, so ids can't be probed.
  - *Effective participant* (§6.2) means a trip-level participant, or a person added to any
    leg by an include override. The author of a contributed leg (`participant_scope = author`)
    is on that leg, but that alone doesn't share the trip; it only matters once the author is
    no longer a participant (Q-16).
  - Removing a participant removes their per-leg overrides on that trip too, so a leftover leg
    include can't keep sharing the trip with them. Legs they contributed stay theirs.
  - The Admin edits only trips they can see, so they can't make a trip invisible to
    themselves (RLS checks the updated row against the read policy too; the policy mirrors it).
  - Responses name other accounts by directory id and display name only; no trips response
    contains anyone's email or OIDC identity (each response is scanned in the tests). Sharing
    settings go only to core editors (the unlisted slug is a capability URL).
  - Tests: `tests/permissions/test_trips_api.py` (every endpoint × every actor, plus what each
    actor sees), `test_trip_guards.py` (the reference triggers as `travel_app`), and the matrix
    (65 actions × 7 actors).
- Rest of the trips API (work-order item 13, D-89; endpoints in [api.md](api.md) §17):
  - Contributions (notes, GPS tracks, own tags on a trip, trip photos) follow the leg rule: the
    author edits and deletes them only while they may still contribute (`policy.
    can_edit_contribution`, which now asks `can_contribute`). A removed participant still reads a
    family trip but changes nothing on it.
  - Q-16: the trip owner may delete (never edit) a leg, note, track, tag or photo whose author is
    no longer on the trip (`policy.can_delete_left_contribution`; SQL
    `app.can_delete_left_contribution`). "On the trip" is the sharing test (trip-level, or
    included on a leg); an account without a person is never on a trip; the owner's own rows
    never count as left. The Admin gets no such right. A participant demoted to Viewer or
    deactivated keeps their rows frozen until the owner removes them from the trip.
  - Stops are core itinerary. Their place must be the editor's own or already on the same trip
    (a place can be a home address; a guessed id must not copy it onto a trip others read). A
    stop's leg, and a photo's leg and stop, stay inside their trip.
  - Leg order: core editors renumber every leg, contributed ones included, through
    `app.reorder_legs`; nothing else on a contributed leg changes.
  - List filters stay within visible trips; a hidden vehicle filters like a missing one (no
    results), so a filter never reveals which visible trips use it. Route versions are read-only
    (rule 5). Photo responses carry metadata only, never file paths.
  - Bulk edit asks the same policy per trip as the single edits and writes nothing if any trip
    refuses (403 lists them).
  - Tests: `tests/permissions/test_trips_api_rest.py` (every new endpoint × every actor, Q-16
    end to end, filters, bulk, route versions), `test_trip_guards.py` (the new triggers, the
    reorder function, Q-16 and the new helpers as `travel_app`), and the matrix (now 95 actions
    × 7 actors; adds note/track/tag/photo/leg rows before and after Bob's removal, tagging, stops
    and their places, leg order).

- Vehicles (work-order item 23, D-240; endpoints in [api.md](api.md) §17):
  - Every endpoint asks `travel.core.policy` (`can_view_vehicle`, `can_manage_vehicle`,
    `can_create_vehicle`, `can_merge_vehicles`, `can_delete_vehicle`, `can_check_vehicle_plate`,
    `can_view_vehicle_private`) and runs under RLS. A hidden or missing vehicle answers 404, a
    visible one the caller may not change 403. Plate and VIN are returned only to the managing
    user (null otherwise, in every response); the Admin edits a visible vehicle but never sees
    its plate.
  - "Is it this one?" never discloses: a guess is tested only against visible look-alikes (make,
    model or nickname required), the answer is true/false per candidate, the SQL function
    answers false for anything the caller can't see, and each user gets 20 guesses a day (429
    after). Viewers can't guess.
  - Recording a family member with an account as today's owner (or a later one) is refused:
    they accept a transfer offer instead (D-360, D-400); the previous manager loses edit and
    plate access only then. Owner persons must be
    visible to the editor (function and trigger), as trip participants.
  - Merging needs the right to manage both vehicles; it moves legs on trips the caller can't see
    without telling them anything about those trips, and the audit log keeps the details.
  - Distance stats show vehicles the caller can't see as one unnamed row without an id.
  - Tests: `tests/permissions/test_vehicles_api.py` (13 SQL/policy actions × 7 actors, 27 API
    cases × 7 actors, the plate check as `travel_app`, the rate limit, overlap/gap/owner-less
    refusals, merge integrity, plate privacy across a merge, delete while used, stats folding and
    the unnamed row).

- Basic photos (work-order item 31, D-220; endpoints in [api.md](api.md) §17):
  - Starting a photo upload asks `policy.can_contribute` (owner and participants, Members and the
    Admin); the session row is the uploader's alone (`media_photoupload`). The worker records the
    photo as the uploader under RLS, so `media_insert` decides again: a participant removed
    while the photo was on its way gets "you can no longer add photos to this trip".
  - The image files are served only through `/media/{id}/thumb|display`, to whoever sees the
    trip (`media_select` and `policy.can_view_trip`), `Cache-Control: private`; responses never
    carry paths. A removed participant's photos follow item 13's rule (Q-16 above).
  - The cover is a core edit (`policy.can_edit_trip_core`; trips 0003's trigger keeps it a photo
    of the same trip), so a participant's photo becomes the cover only when the owner picks it.
  - Tests: `tests/permissions/test_photos_api.py` (14 actions × 7 actors at the SQL/RLS and
    policy levels, every new endpoint × every actor through the API, the removed participant),
    `test_matrix.py` (the cover row now asks the policy too).

- Catalog UI endpoints (work-order item 20, D-90; endpoints in [api.md](api.md) §17):
  - `GET /persons` returns the people RLS shows (family-visible, created by me, my own, on a
    trip I can see, owners of vehicles I can see); the policy (`can_view_person`) agrees row by
    row. `POST /persons` needs `policy.can_create_person` (Admin/Member). `POST /me/person`
    creates a person and links the caller's account once (`can_create_own_person`); the SQL
    guard `app.guard_user_update` already allows linking only to a person the account manages
    (or by the Admin), so an existing person can't be claimed.
  - `GET /trips/map` uses the trips list's filters over `policy.visible_trips`; stops and legs
    come from those trips only, under RLS. `GET /reference/airports` and `GET /reference/places`
    (city search, item 14) are reference data (no RLS), for signed-in family members.
  - Legs' `origin_stop_id`/`destination_stop_id` accept only a stop of the same trip that the
    caller can see; hidden, missing and other-trip stops all answer 422 `unknown stop`.
  - Tests: `tests/permissions/test_catalog_ui_api.py` (every new endpoint × every actor, what
    each sees on the map and in the people list, own-person creation, leg stop references) and
    the matrix rows `create_person`, `link_own_new_person`, `link_own_account_to_kid` (now
    98 actions × 7 actors).

- The complete trip page (work-order item 21b, D-113; endpoints in [api.md](api.md) §17):
  - `PATCH /persons/{id}` asks `policy.can_edit_person`: a person the caller can see (404
    otherwise), changed by the Admin or by its managing user when that user is a Member. Accounts
    migration 0005 adds `app.can_create()` to `person_update`, so a Viewer can no longer update
    even their own linked person at the SQL level (the matrix said ❌ already).
    `PersonOut.can_edit` follows the same rule; `manages` names the managing user.
  - `POST /purposes` asks `policy.can_create_purpose` (Admin/Member; `purpose_write` agrees);
    `PATCH /purposes/{id}` finds only the caller's own purposes (anyone else's: 404) and asks
    `policy.can_edit_purpose`. No delete: purposes are archived.
  - `GET /reference/airlines` is reference data (no RLS) for signed-in family members, like
    airports and places. `LegOut`'s airline and airport labels come from the same tables.
  - Tests: `tests/permissions/test_trip_page_api.py` (every new endpoint × every actor, the
    trip status filter) and the matrix rows `edit_own_person`, `edit_alice_person`, `edit_kid`,
    `create_purpose`, `edit_alice_purpose` (now 113 actions × 7 actors).

- Territory statistics (work-order item 28, D-180; statistics.md §15.2):
  - `stats_territoryvisit` and `stats_tripterritorystate` are derived rows per trip. SELECT:
    `app.is_family() AND app.can_view_trip(trip)`, so a person's statistics show each caller
    exactly the trips they could open (an Admin sees a member's private trips in nobody's
    stats). INSERT/UPDATE/DELETE: `app.trip_owner(trip) = app.user_id() AND app.can_create()`:
    the refresh always runs as the owner (the nightly job per user, D-87; the
    `stats.refresh_territories` task in the owner's context), so the Admin editing a trip, a
    contributor adding a leg or a Viewer opening the page only *queues* that refresh.
  - The API asks `policy.is_family` and `policy.can_view_person` (404 for a person the caller
    can't see; 422 when the caller has no person and names none) and finds stale trips among
    `policy.visible_trips`; no new policy function. Nothing reaches the public snapshot tables.
  - Tests: `tests/permissions/test_territory_stats_api.py` (both endpoints × every actor: Bob's
    countries from exactly the trips each caller sees, the private person 404, stale trips queue
    the owner's refresh; as `travel_app`: rows and states visible per actor agree with
    `policy.can_view_trip`, only the owner inserts, deletes or updates, not even the Admin who
    may edit the trip). The matrix rows above are covered there, not in `test_matrix.py`.
- Distance and flight statistics (work-order item 29, D-210; statistics.md §15.3):
  - No table of its own: each request reads `trips_leg`, `trips_route`, `trips_tripparticipant`,
    `trips_legparticipantoverride` (and `flights_flightlink`/`flights_flightrecord`, own-only) as
    the caller under RLS, starting from `policy.visible_trips` (confirmed only). The API asks
    `policy.is_family` and `policy.can_view_person` like the territories; no new policy function.
    A linked flight record fills a blank airline, aircraft or class only for whoever can read it
    (its owner). Nothing reaches the public snapshot tables.
  - Tests: `tests/permissions/test_distance_stats_api.py` (both endpoints × every actor: Bob's
    airports and flights from exactly the trips each caller sees, excluded legs likewise, the
    private person 404, 422 without a person; as `travel_app`: the legs the service returns and
    the leg rows themselves follow trip visibility per actor).
- Routing (work-order item 25, D-92; endpoints in [api.md](api.md) §17):
  - `POST /routing/route` needs `policy.can_propose_route` (Admin/Member; Viewers are
    read-only, 403). Proposals are cached per user in `routing_routerequestcache`: RLS shows and
    deletes only the caller's own rows, and only Admins/Members may write them.
  - `POST /legs/{id}/routes` needs `policy.can_save_route_version` (= editing the leg); RLS
    `route_insert`, `routesimp_insert` and `leg_update` check it again. The geometry comes from
    the caller's own cached proposal, so one user can't save another's drawing; a leg the caller
    can't see answers 404.
  - `POST /legs/{id}/routes/edited` (item 26, D-93) is the same action ("A leg's route: save a
    new version") with the same check; proposal pieces come only from the caller's own cache
    (another user's are "expired", 409) and version pieces only from saved versions of the same
    leg (else 422), so the editor can't copy geometry from a leg the caller can't edit. Tests:
    `tests/permissions/test_route_edits_api.py` (every actor; the SQL side is the existing
    `add_route_version` row, a `hand_edited` insert).
  - Tests: `tests/permissions/test_routing_api.py` (both endpoints × every actor, the
    own-proposal rule, versions never changed) and the matrix rows `propose_route`,
    `view_alice_route_cache`, `delete_alice_route_cache`, `save_route_version_on_bobs_leg`
    (now 102 actions × 7 actors).
- Map matching (work-order item 24, D-270; routing.md §13.3):
  - `POST /legs/{id}/routes/match` and `GET` of its state need `policy.can_request_map_match`:
    saving a route version on the leg (`can_save_route_version`) **and** being its points owner
    (the trip owner for a core leg, the author for a contributed one), because the match reads
    that person's raw history. Others get 403 (a leg they can't see, 404); the state shows them
    `can_request: false` and no attempt.
  - `trips_mapmatch` is owner-only: `own_all` lets the points owner read and write their own
    attempts, and insert or update only for a leg they may edit
    (`app.can_edit_leg`, `app.leg_points_owner(leg_id) = owner_id`). The worker acts as that
    owner; the new version goes through `route_insert` like any other.
  - Tests: `tests/permissions/test_map_match_api.py` (every actor, both legs) and the matrix
    rows `request_map_match_core`, `request_map_match_bobs_leg`, `view_alice_map_match`,
    `update_alice_map_match`.
- Trip spreadsheet import (work-order item 14c-1, [trip-sheet.md](trip-sheet.md) §28.10,
  D-100 to D-102):
  - Uploads of kind `trip_sheet` need `policy.can_import` like every import (Viewers 403).
    Preview, commit and discard need `policy.can_commit_trip_sheet` (the batch's owner, never
    the Admin); RLS hides other users' batches, so they answer 404.
  - `trip_sheet_record` (one parsed tab) and `trip_sheet_link` (key → trip) are raw history:
    policy `own_all` for every command (`owner = app.user_id()` and the family check; writes
    need `app.can_create()`). Their WITH CHECK also requires the record's batch, a record's or
    link's trip and a link's last record to be the owner's own, so a key can never stand for
    someone else's trip, even one the Admin could edit (`policy.can_reimport_trip`). A trigger
    keeps a record's parsed columns immutable; only the commit's outcome (`outcome`, `trip`,
    `committed_at`) is filled in later. A deleted trip leaves its link with `trip` empty, so a
    later import skips it (rule 7).
  - Writes go through `travel.trips.services` as the caller with the API's checks
    (`can_create`, `can_add_participant`, `can_tag_trip`, `can_use_place`, `can_use_vehicle`,
    `can_set_leg_participation`), marked `in_app=False` so they don't count as in-app edits.
  - Tests: `tests/permissions/test_trip_sheet_api.py` (preview, commit, discard, upload kind and
    template × every actor; the batch, trip and immutability rules and the link outliving its
    trip as `travel_app`) and the matrix rows `view_alice_trip_sheet`, `import_trip_sheet`,
    `commit_own_trip_sheet`, `commit_other_users_batch` (never), `reimport_other_users_trip`
    (never), `edit_alice_sheet_content` (never) (now 108 actions × 7 actors).
  - Applying a flagged sheet (item 43g, D-280) needs `can_edit_trip_core` and
    `can_resolve_review_flag`, which means the trip's owner. It reads the owner's parsed tab
    and moves their link, which RLS allows to no one else. It writes the trip only through the
    importer's `Writer`, with the same checks as above. The audit row is a plain INSERT as the
    caller (`actor = app.user_id()`), because travel_app reads audit rows back only in their own
    top-level transaction.
  - Tests: `tests/permissions/test_sheet_apply_api.py` (look and apply for every actor; as
    `travel_app`, the Admin and bob can't read alice's tab, can't move her link, and can't write
    an audit row in her name) and the matrix row `apply_alice_sheet_version` (now 122 actions × 7
    actors).

- Roles and contributions in the UI (work-order item 33, D-300; frontend-patterns.md §4):
  - Every trip response (list, detail, bulk answer) carries `access`, built by
    `policy.trip_access` from the functions the endpoints ask: `edit` (`can_edit_trip_core`),
    `delete`, `contribute`, `add_leg` (`new_leg_kind`), `edit_people`
    (`can_remove_participant`), `edit_stops`, `reorder_legs`, `set_cover`
    (`can_set_trip_cover`, new: the cover rule had used `can_edit_trip_core` directly),
    `set_my_legs` (`can_set_own_leg_participation`, new: `can_set_leg_participation` for the
    caller's own person), `review_flags` (`can_resolve_review_flag`), and `read_only` ("viewer",
    "not_on_trip") saying why `contribute` is false. No new action: the matrix rows above
    are unchanged. The list asks the same functions with one participation lookup per page
    (`participating_trip_ids`, passed as `on_trip=`).
  - Viewer-owners (note above): trips migration 0013 adds `app.can_create()` to
    `app.can_edit_trip_core`, `app.can_delete_left_contribution` and the `trip_update` and
    `trip_delete` policies; `can_edit_trip_core`, `can_delete_trip` and
    `can_delete_left_contribution` agree. Every rule built on core edits (stops, legs, people,
    leg order, cover, sharing) follows.
  - API gaps checked: no contribution the policy allows lacks an endpoint (notes, photos, own
    legs, own tags, "I was on this leg", consent for the trip, each note and each photo); GPS
    tracks and photo captions have endpoints but no UI yet (T22; a later photo item).
  - Tests: `tests/permissions/test_trip_access.py` (the block per actor on the family trip; list
    = detail = `policy.trip_access` = each endpoint's own policy function, for every actor and
    every trip they see, and in the bulk answer; the Viewer-owner as `travel_app`, through the
    policy and through the API, the Admin still editing, a Member owner still deleting a left
    contribution).

- Transfers (work-order item 35, D-360; data-model.md `transfer_offer`):
  - **Offer:** `policy.can_offer_trip` (the trip's owner, any active role, confirmed trips) and
    `can_offer_vehicle` (its managing user, unmerged); `app.offer_transfers` (SECURITY DEFINER,
    trips 0015) checks the same after locking each row, that the recipient passes
    `app.can_receive_transfer` (active Admin or Member, not the caller) and that nothing is
    offered twice. The Admin offers only what they own or manage: taking someone's trip away
    is not an Admin power (D-17). A vehicle owned today by the offerer's person needs a
    recipient with a person (they become its owner from the accept day).
  - **Accept:** `policy.can_decide_transfer_offer` (the recipient, while an Admin or Member);
    `app.accept_transfer_offers` checks inside that every offer is the caller's, pending and
    not expired, and that each trip is still the offerer's (each vehicle still managed by
    them). It changes `trip.owner` (core 0002's guard lets only the owner role do that) and the
    purpose (to the recipient's of the same name), drops detection evidence (remembered as
    rejected for the old owner), and, for a vehicle, `created_by` and possibly today's owner.
    Everything else follows from the owner: `access`, visibility (the old owner keeps the trip
    only if their person is on it or it's family-shared), contributions (their authors keep
    them; the old owner's core legs stay core, so the new owner edits them).
  - **Decline / withdraw / expire:** plain updates under RLS; a guard trigger allows only the
    recipient's `declined`, the offerer's `withdrawn` and anyone's `expired` once `expires_at`
    has passed, once, and fixes every other column.
  - **Vehicle handovers** (replacing D-240's instant one): `app.replace_vehicle_ownership`
    refuses a history whose new managing user is another account reached through today's
    owner person, or whose period starting after today names another account's person (M-1,
    vehicles 0004, D-400); `app.guard_ownership_handover` refuses the same in a direct period
    write (any period that hasn't ended);
    `app.guard_vehicle_creator` keeps `created_by` for the accept; `app.guard_vehicle_offered`
    refuses merging a vehicle with a pending offer.
  - `access.transfer` (`can_offer_trip`) joins the trip's permissions block (D-300).
  - Tests: `tests/permissions/test_transfers_api.py` (offer, accept, decline, withdraw per actor
    through the API and as `travel_app`; the functions refuse whoever the rule refuses; no
    direct insert, delete or accept; reads by the two accounts only; expiry; trip delete
    withdraws; a pending offer blocks a merge, an expired one doesn't; a merged-away trip can't
    be offered; vehicles both ways and the refused handover, today's or a future one; the email has no names),
    `tests/permissions/test_trip_access.py` (`transfer` per actor, the Viewer-owner's `true`),
    `tests/test_trip_merge.py`, and the matrix rows `offer_alice_family_trip`,
    `accept_trip_offer_to_self`, `read_alices_offer_to_carol` (then 128 actions × 7 actors; item 38 made it 132).

- The Admin's direct owner change (work-order item 47, D-500; Adam's request, 2026-12-15):
  - **Who:** `policy.can_reassign_trip` = an active Admin, on a confirmed trip they can see (the
    "vis" of core edits); the recipient passes `policy.can_own_trips` (an active Admin or Member,
    the Admin included). Everyone else keeps the offer and accept round (D-360). This narrows
    D-17 / D-360's "nobody takes a trip from its owner" for the Admin alone, by Adam's request;
    private trips of others stay out of reach (the Admin can't see them, §6.1).
  - **SQL (trips 0018):** `app.reassign_trips(trips, recipient)` (SECURITY DEFINER) locks the
    trips, checks `app.can_reassign_trip` for each (refusing upload-token contexts) and calls
    `app.reassign_trips_core(trips, recipient, actor, via)`, which raises for anyone but the
    owner role, so `travel_app` can't call it directly. The core does what
    `app.accept_transfer_offers` does: owner, purpose by name, detection evidence dropped and its
    fingerprint remembered as rejected, a pending offer of the trip withdrawn, one
    `trip_reassign` audit row (`via` app or command; the command's actor is NULL). The public
    triggers reset the giver's sharing on any owner change (N-2, D-450). `app.can_own_trips(u)`
    runs with the caller's rights, so it tells nobody but the Admin another account's role.
  - **API:** `POST /transfers/reassign {trips, to_user}` (all or nothing; 403 for anyone but the
    Admin, before any trip is looked up; 404 a trip the Admin can't see; 422 a candidate or a
    recipient who can't own trips), `GET /transfers/reassign/owners` (Admin only).
    `access.reassign` joins the trip's permissions block. Server: `manage reassign_trips`
    (owner role, dry run by default).
  - Tests: `tests/permissions/test_reassign_api.py` (every actor through the API; the functions
    as `travel_app`, the core closed to every app caller, a Viewer recipient refused, the role
    oracle closed; the command's filters, dry run and refusals), the matrix row
    `reassign_alice_family_trip` (Admin only), `test_trip_access.py` (`reassign`), and the
    public reset in `tests/test_public_snapshots.py`.

- Duplicate trips (work-order item 34, D-320; data-model.md "Merging and joining trips"):
  - **Merge** needs `policy.can_merge_trips(user, survivor, other)`: two confirmed trips of the
    same owner, both of which the caller may edit (`can_merge_trip` = confirmed and
    `can_edit_trip_core`): a Member who owns both, or the Admin on two trips they see. Two
    owners' trips are never merged, not even by the Admin: that would take a trip from its owner
    without their say (D-17). Candidates merge in the review queue (`can_review_candidate`).
  - **Join** needs `policy.can_join_trip(user, survivor, other)`: the caller owns `other` (and may
    delete it), may contribute to `survivor` (someone else's confirmed trip they're on;
    `can_join_into`), and `survivor` isn't public unless `other` is (D-109). What moves becomes
    the joiner's contributions; the survivor's people, itinerary and sharing stay its owner's,
    so a join never adds anyone to the trip and never widens its audience.
  - Consent: each note's and photo's own consent moves unchanged; a person on both trips keeps
    the narrower participant consent; a merge gives the survivor the narrower visibility. The
    preview lists who will newly see (or no longer see) each trip's content and whose moved
    contributions will be frozen there (authors not on the survivor, Q-16).
  - `access.merge` (`can_merge_trip`) and `access.join` (`can_join_into`) join the trip's
    permissions block (D-300). `policy.can_check_duplicates` (Admin, Member) guards the offers.
  - SQL (trips 0014): `app.can_merge_trips(s, o)` and `app.can_join_trip(s, o)` mirror the policy;
    `app.merge_trips` / `app.join_trip` (SECURITY DEFINER) check them after locking both trips
    (`app.lock_trips_for_merge`, which itself refuses callers who may do neither), refuse while
    a transfer of either is pending, move rows in place and write the audit row
    (`trip_merge` / `trip_join`). They run with the owner's rights because RLS rightly stops
    even the trip owner from moving someone else's note or photo. `trips_tripduplicatedismissal`
    is own-only (insert only for two trips the caller can see) and closed to upload tokens.
  - Tests: `tests/permissions/test_trip_merge_api.py` (merge and join per actor through the API
    and as `travel_app`; the Admin can't merge two owners' trips; the functions refuse whoever
    the rule refuses; dismissals own-only), `tests/test_trip_merge.py` (integrity, the
    foreign-key catalog check, join), `tests/test_trip_duplicates.py` (the heuristic, visibility,
    dismissals), `tests/permissions/test_trip_access.py` (`merge`, `join` per actor) and the
    matrix rows `merge_alice_trips`, `join_own_trip_into_family_trip`, `dismiss_duplicate` (now
    125 actions × 7 actors).

### 6.4 Row-level security policies

Every table with an owner/author column has RLS enabled. A test enumerates all tables in the
schema and fails if any user-owned table lacks RLS or a policy for each command.

| Table group | SELECT | INSERT | UPDATE | DELETE |
|---|---|---|---|---|
| `location_point`, `point_rollup`, `timeline_segment`, `raw_file`, `import_batch`, `flight_record`, `trip_sheet_record`, `trip_sheet_link`, `coverage_report`, `detection_run`, `rejected_candidate`, `device_token`, `push_subscription`, `integration_setting`, `user_preference`, `tag` | `owner = app.user_id()`; `device_token` also by hash in the `ingest` context | same; points: Admin/Member only, and a named device must be the owner's unrevoked token | same (points/raw files: never, trigger; tokens: name and counters only, revocation final) | owner (points: purge only; push: also `app.release_push_endpoint` for an endpoint the caller presents, accounts 0008) |
| `trip` | `app.trip_visible(...)`, and a candidate only for its owner (`status = 'confirmed' OR owner = me`, trips 0010; `app.can_view_trip` likewise, so every part of a candidate is hidden too) | `owner = me AND app.can_create()` | `app.can_create()` and: owner, or the Admin on a confirmed trip they can see (trips 0013: not a Viewer-owner) | `owner = me AND app.can_create()` |
| `trip_detection` (item 18) | `owner = me AND app.is_family()` | `owner = me AND app.can_create()` and the trip is mine | same | same |
| `leg`, `route` | `app.can_view_trip(trip)` | core editor, or contributor with `author = me` | core editor on core legs, author on own (while they may contribute) | same as update; legs also the trip owner once a contributor left the trip (Q-16) |
| `stats_territoryvisit`, `stats_tripterritorystate` (item 28) | `app.can_view_trip(trip)` | trip owner (`app.trip_owner(trip) = me`) and `app.can_create()` | same | same |
| `routing_routerequestcache` | `owner = me AND app.is_family()` | `owner = me AND app.can_create()` | same | same as select |
| `stop` | view trip | core editor; the place the editor's own or already on the trip (trigger) | core editor | core editor |
| `trip_participant` | view trip | core editor, and the person is visible to them | core editor; own `public_consent` via function; the person stays visible | core editor |
| `leg_participant_override` | view trip | core editor, or a person I manage who may contribute; the person visible to me | same | same |
| `trip_note`, `media`, `trip_tag`, `track_contribution` | view trip | contributor and `author = me` | `author = me` while they may contribute (trip photos; vehicle photos and avatars as before) | same, or the trip owner once the author left the trip (Q-16) |
| `trips_tripduplicatedismissal` (item 34) | `owner = me AND app.is_family()` | `owner = me AND app.can_create()`, both trips visible | same | same |
| trips merge functions (item 34, `trips` 0014; SECURITY DEFINER) | `app.can_merge_trips(s, o)`, `app.can_join_trip(s, o)`: true/false, the policy's rules | `app.merge_trips(s, o)`: `can_merge_trips`; moves the other trip's rows in place; audit row | `app.join_trip(s, o)`: `can_join_trip`; the joiner's contributions; audit row | `app.lock_trips_for_merge`: refuses callers who may do neither; pending transfers refuse |
| `trips_transferoffer` (item 35, trips 0015) | `from_user = me OR to_user = me` (family) | none (`WITH CHECK (false)`: `app.offer_transfers` only) | from or to; guard: decline (to), withdraw (from), expire (due), once; content fixed; accept only `app.accept_transfer_offers` | none (`USING (false)`) |
| reassign functions (item 47, trips 0018) | `app.can_reassign_trip(t)` (SECURITY DEFINER: the Admin, a confirmed trip they see, no upload token), `app.can_own_trips(u)` (invoker: the caller's view of `accounts_user`) | — | `app.reassign_trips(trips, recipient)` (SECURITY DEFINER): `can_reassign_trip` for each after locking, then the core; `app.reassign_trips_core` raises unless the owner role runs it; audit row | — |
| transfers functions (item 35, SECURITY DEFINER) | `app.transfer_pending(kind, id)` (only for what the caller sees), `app.can_receive_transfer(u)`, `app.transfer_recipient_ids()` | `app.offer_transfers(to, trips, vehicles, expires)`: owner / managing user, after locking; recipient an active Admin or Member | `app.accept_transfer_offers(ids)`: `can_create`, offers the caller's, pending, unexpired, objects still the offerer's; audit row | deleting a trip or vehicle withdraws its offers (trigger) |
| `media_photoupload` (item 31) | `owner = me AND app.is_family()` | `owner = me AND app.can_contribute(trip)` | `owner = me` | `owner = me AND app.is_family()` |
| `vehicle`, `vehicle_ownership` | `app.can_view_vehicle(v)` | any member | `app.can_manage_vehicle(v)` | managing user |
| `vehicle_private` | managing user | managing user | managing user | managing user |
| vehicles functions (item 23, `vehicles` 0003; SECURITY DEFINER) | `app.vehicle_plate_matches(v, last4)`: true/false, false unless `can_create` and `can_view_vehicle` | `app.replace_vehicle_ownership(v, periods)`: `can_manage_vehicle`, every owner person `can_view_person` | `app.merge_vehicle(s, t, …)`: `can_manage_vehicle` on both; moves every leg; audit row | delete trigger: never while a leg names it (every role); `ownership_person_guard`: `travel_app` writes only visible owner persons |
| `home_period` | `managed_by = me OR (shared_with_family AND app.is_family())` | `managed_by = me AND app.can_create()` and a person I manage (history 0016: Viewers write none) | `managed_by = me AND app.can_create()` | same |
| `person` | `visibility = family` or creator or linked user or on a trip I can view | any member | managing user or Admin | managing user |
| `user` | own row (active) or Admin or `auth` context; family reads `accounts_userdirectory` (id, display name, person, active; `app.is_family()`) | `auth` context or Admin | own row, Admin, `auth` context (guard triggers: role, identity, active flag) | none (deactivate instead) |
| `access_request`, `allowlist_entry`, `invite`, `audit_log` | Admin (the form context: the allowlist, invites, and requests of its own transaction) | the form context: a bare pending request, naming an invite only if it redeemed it in this transaction (accounts 0007, 0008) / Admin | Admin; requests: content fixed, decided once by the acting Admin (guard, accounts 0007); invites: the form context marks an open one used and nothing else, a used one stays used (guard, accounts 0008) | Admin |
| reference datasets | everyone (no RLS) | owner role only | owner role only | owner role only |

**Implementation notes (milestone 1.3).** Policies are in `backend/travel/core/migrations/0002_row_level_security.py`;
helpers live in schema `app` and are executable only by `travel_app`. Guard triggers enforce
column rules RLS cannot: only the Admin changes roles or (de)activates accounts; identity fields
change only at login; trip owners change only through a transfer (`app.accept_transfer_offers`, item 35) or the Admin's direct change (`app.reassign_trips`, item 47); leg author/trip/contribution
status are fixed; only a participant (or their managing user) sets their public consent;
contributions keep their author. Account privacy (D-76) is `core` migration 0002 tightened by
`accounts/migrations/0003_user_directory.py`; the only view `travel_app` may read is listed in
`db_privileges.APP_READABLE_VIEWS`. Every request runs in one transaction with
`app.user_id` set by `RlsContextMiddleware`; workers use `rls_context(user_id)`, and jobs that
cover every user use `travel.core.jobs` (below).

**Trips API (work-order item 6).** `trips/migrations/0003_trip_api_guards.py` adds the person
visibility checks above, makes deleting a contributed leg need the same right as editing it
(the author, while they may still contribute), and adds triggers for references, which
foreign keys check without RLS: a trip's purpose belongs to its owner and its cover photo to the
trip; a leg's stops belong to its trip and its current route is one of its own versions (these
apply to every role); a leg takes only a vehicle the acting user can see (owner role exempt).
Each fires only when the column is set or changed, so an existing reference never blocks an
unrelated edit.

**Rest of the trips API (work-order item 13, D-89).** `trips/migrations/0004_contribution_rules.py`
tightens the update and delete policies of notes, tracks, trip tags and trip photos to
`author = me AND app.can_contribute(trip)` (as legs), and adds the Q-16 branch
`app.can_delete_left_contribution(trip, author)` to their delete policies and to `leg_delete`.
Helpers: `app.user_person(u)` (another account's person; family only) and
`app.is_person_on_trip(t, p)` (only for trips the caller can see), so neither is an oracle.
Triggers: a stop's place must pass `app.can_use_place` (own, or already on the trip; owner role
exempt), a stop's leg and a photo's leg and stop must belong to the same trip (every role). The
photo update check now also refuses moving a photo onto a trip its author can't contribute to.
`app.reorder_legs(trip, ids)` is SECURITY DEFINER: it checks `app.can_edit_trip_core`, takes the
same advisory lock as leg creation, requires every leg exactly once and sets only `sequence`.

**Periodic jobs across users (work-order item 9, T8, D-87).** The worker stays `travel_app`;
nothing uses BYPASSRLS and there is no extra role. A nightly job first lists the users it
applies to with `app.job_user_ids(roles)` (`core/migrations/0003_job_user_enumerator.py`):
SECURITY DEFINER, owned by the owner role, pinned `search_path`, executable by `travel_app` only,
returning bare ids of active accounts with one of `roles`, and only in the system context `jobs`
with no user set (any other context gets no rows; the `jobs` context itself grants no rows, since no
policy mentions it). `travel.core.jobs.run_per_user` then runs the job body once per user, each
in its own transaction with that user's transaction-local context, so the body reads and writes
exactly what that user could. A failing user is rolled back and logged (job, account id,
exception class) and the others continue. A session advisory lock on a dedicated connection
makes a second concurrent run of the same job skip. No user-facing action was added, so the
matrix (§6.3) is unchanged. Tests: `tests/permissions/test_user_jobs.py`, as `travel_app`
(the function's shape and grants, ids only and only active users with the roles, nothing outside
the `jobs` context, one transaction and one user's rows per body call, no context left behind,
failure isolation, the run lock with a real second connection and a concurrent thread, the
`stale_uploads` job end to end).

**Trip detection (work-order item 18, D-200).** `trips/migrations/0010_tripdetection.py` makes
candidates owner-only in SQL whatever their visibility (above), adds the own-only
`trips_tripdetection`, and guards rule 7 in the database: trip detection writes under the system
context `detection` (it grants no rows), and triggers refuse, in that context only, any insert,
update or delete of a trip that is confirmed, locked or edited in the app (`app.trip_protected`),
or of its legs, stops, participants, leg overrides, routes and (flights 0005) flight links;
setting `needs_review` is the one change allowed. Detection itself may only insert unreviewed
candidates (status `candidate`, not locked, not edited). Other contexts (the owner's own edits,
imports) are unaffected. Tests: `tests/permissions/test_review_api.py` (every endpoint per
actor; shared candidates invisible and unchangeable in SQL; evidence only for one's own trip;
the Admin can't confirm a candidate in SQL) and `tests/test_trip_detection.py` (the guard).

**Detection settings, suggestions, place cleanup and the trip comparison (work-order item 22,
D-250).** No new table or policy: settings are the caller's own `user_preference` row; attaching
a suggestion runs as the caller (not the `detection` context), needs `can_review_candidate` on
the candidate and `can_edit_trip_core` and `can_edit_stops` on the target, and the target must
be listed in the candidate's own evidence (`suggested_for`, only ever the owner's confirmed
trips), so the Admin can't send another member's detection anywhere. Unused detection places
are deleted under the owner's RLS (`place_delete`: own rows only); a place a stop the caller
can't see still uses is kept (the foreign key refuses the delete inside a savepoint). The trip
comparison reads points and segments as the caller under `travel_app` and writes nothing.
Tests: `tests/permissions/test_review_api.py` (settings and attach per actor; another user's
detection places can't be cleaned up in SQL), `tests/permissions/test_coverage_api.py` (the
comparison per actor), `tests/test_trip_comparison.py` (another user's history is invisible to
it even by owner id).

**Performance notes (milestone 2.3).** Policies on large tables write the role check as
`(SELECT app.is_family())`, so PostgreSQL computes it once per statement (an InitPlan) instead of
once per row; same rule, `history/migrations/0007_rls_once_per_statement.py` (points, segments,
coverage). Under RLS, a query condition is used as an index condition only if its operator is
LEAKPROOF; PostGIS operators such as `&&` are not, so spatial lookups as `travel_app` go through
leakproof bigint keys instead (§14).

### 6.5 Public pages: separate read-only path

Built in work-order item 38 (D-420); profiles, the interactive map, times, indexing and the
trimmed ends in item 39 (D-440); zones and trims keyed by the crossing, pinless homes, the
sweep and the other second-delta-review fixes in item 42d (D-450).

- **The builder is the only writer.** It is SQL owned by the owner role (`public` migration
  0002): `public.public_trip_content(trip)` computes the allowlist below and
  `public.public_build_trip(trip)` writes `public_publictripsnapshot`, its
  `public_publicmediafile` rows and the owner's `public_publicprofilesnapshot`. The runtime role
  has no privilege on any `public_*` table; it can only ask for a rebuild from the database's
  own state (`app.public_rebuild`, `app.public_process_queue`), a sweep
  (`app.public_queue_stale`), as a core editor or the owner the preview and status, or as the
  owner the page's withdrawal (`app.public_unshare`).
- **Allowlist** (a test compares each snapshot table's columns with `PUBLIC_*_FIELDS`):
  - title, and the owner's public description;
  - dates at the trip's precision; times only when the owner ticks them (`public_show_times`,
    Q-11): then each stop's local arrival and departure time ("HH:MM", exact times only); leg
    times never;
  - the map: each published leg's current route, simplified (~30 m), **clipped by the privacy
    zones**, then each end the zones made **trimmed a further 100–300 m** along the line (an
    HMAC of the zone and the crossing's 10° sector from its centre with a secret key,
    `public_publicsettings.trim_key`: the same on every rebuild and on every page, leg and
    direction leaving a home along one road, unknowable from outside; D-450), with its mode only
    for line styling
    (D-36); drawn as a server-made SVG and, with script, as an interactive MapLibre map of the
    same lines (`/t/<slug>/map`, GeoJSON of the lines and their mode only) on the app's basemap;
  - stops outside the zones as town-level labels (the GeoNames town the place is or is near,
    else its region, else its country; never the place's own name or address), with a local
    date when the stop has one; a stop on a leg the consent rules leave out is left out too;
  - the names of participants who set `public_consent`;
  - notes whose own flag is set, by the owner or a consenting participant (the author named
    only with their consent);
  - photos the owner picked (`public_selected`) whose author agreed (`public_consent`) and is
    the owner or a consenting participant, as the stored stripped re-encodes (D-220), at
    `/pm/<id>` with the id an HMAC of the link and the photo with the secret key (D-450);
  - route attributions;
  - the owner's profile (`public_publicprofilesnapshot`): address, name, bio, a picture (the
    stripped 400 px thumbnail re-encode of one of the owner's own photos, D-220, at
    `/pm/<keyed id>/avatar`), whether it may be indexed, and the listed trips.
- **Legs:** someone else's contributed leg only with that person's consent; the owner's legs
  unless every person on them is someone else who didn't agree.
- Nothing else is ever copied: no purpose, tags, vehicles, flight details, labels, times (unless
  ticked; leg times never), notes without consent, captions, home data, stops' names or addresses, participants without
  consent, GPS tracks, raw points, emails. The trip's own `notes` and the `notes` on each stop
  and leg (item 14b) are private and never copied at all.
- **When:** triggers on every source table (trips, legs, stops, places, participants, leg
  overrides, notes, tracks, photos, home periods, Google HOME hints, persons, accounts) queue
  each public trip they touch and defer the worker task `public.build_snapshots` in the same
  transaction; the hourly `public.sweep` re-queues snapshots built with another radius or
  builder version and failed builds, and defers a build whenever any trip is still marked (its
  job may have been lost, D-450); a build that had to skip a trip another transaction held
  leaves a retry a minute later. Sharing off, deletion, leaving `confirmed`, an inactive owner
  and a transfer withdraw the snapshot at once; a failed build withdraws it (fail closed). A
  transfer also clears the giver's times opt-in, description, photo picks and link; turning
  sharing on again, or taking a listed trip off the profile, makes a new link (D-450).
- Public views are a separate URLconf (`travel/public/urls.py`) using the `public` DB alias,
  which connects as `travel_public`; each read runs in a transaction that starts with
  `SET LOCAL ROLE travel_public` and is rolled back. That role has `SELECT` on the three
  snapshot tables only, so even a bug in a public view cannot read a private column.
- Every page sends `X-Robots-Tag: noindex, nofollow` and `<meta name="robots" content="noindex,
  nofollow">`, except a profile whose owner opted in to indexing (`allow_indexing`, recorded
  with `indexing_allowed_at`): `/u/<profile>` and its `/u/<profile>/<slug>` pages then send
  `index, follow, noarchive`; `/t/` links, the map data and photos stay `noindex` always. Every
  page sends `Referrer-Policy: no-referrer` and a strict CSP (`default-src 'none'`, the one
  style block by hash); profiles and trips without lines run no script; a trip page with lines
  may load only the map bundle from this origin (`script-src 'self'`, no inline script, no
  eval; the bundle's hashed names from the SPA build's Vite manifest,
  `travel/public/assets.py`), its styles from this origin, and tiles, styles and glyphs from
  the basemap's host (`BASEMAP_ORIGIN`, OpenFreeMap: no new third party). With the self-hosted
  basemap (D-480) the same page may load tiles, glyphs and sprites from `/pm/basemap/…` on this
  origin: no login, no cookie, rate-limited per address, only while public pages are on and
  `TRAVEL_BASEMAP_PUBLIC` is set (default off), an allowlist of archive and asset paths with
  nothing user-owned behind it (`/basemap/…` for members stays behind the login wall). The server-drawn
  SVG stays until the map has drawn, so nothing depends on the script. Pages read and set no
  cookie (`PublicPagesMiddleware` strips them before the session middleware). Unlisted pages
  are at `/t/<22-character random slug>`; listed trips also appear on the owner's profile
  `/u/<profile>` (and `/u/<profile>/<slug>`) only while the profile is enabled.
- Pages answer only while `TRAVEL_PUBLIC_SHARING` is on and the scope is `all` (or on a DEBUG
  server's own host names; its public names answer nothing, D-96).
- **Privacy zones:** always on. Every non-rejected home period with a point (homes and long
  stays, any dates) of the owner, of every trip-level and per-leg participant and of every
  contributor, plus those accounts' Google HOME hints, makes a zone of one server-wide radius
  (`TRAVEL_PRIVACY_ZONE_RADIUS_M`, default 1 km, at least 200 m; Q-11), and the route is
  clipped with `ST_Difference` after simplification, so no published vertex lies inside a zone.
  Each zone's centre is moved a keyed distance (up to a third of the radius) in a keyed
  direction off the home, keyed by the home's 0.01° cell (so records of one home share it),
  and the zone is a third of the radius wider: the home keeps at least the radius on every
  side, and even exact edges locate only the moved centre (D-450). This removes the start and
  end near home, and any other pass near a home; the trim then moves each new end off the
  zone's edge, the same way on every page. A home without a map pin (an address only: there
  is no forward geocoding) makes no zone, so a trip with such a home of anyone on it is not
  published at all until it has a pin (fail closed); the preview and the sharing status count
  such homes (never which or whose), turning sharing on is refused while any exist, and the
  Homes page marks them. The per-trip `privacy_zone_*` columns are unused (one owner can't
  switch off zones protecting others).
- Rate limiting per IP on all public routes (PostgreSQL-backed counters: 60 pages and 600
  photos and map-data requests a minute) plus Cloudflare at the edge.
- **Leak tests:** fixtures fill every private field with a unique sentinel string, publish the
  trip, render every public page, the map data, every photo and the profile picture (a
  re-encode of a JPEG full of metadata), and assert no sentinel, photo metadata or stop time
  (times off) appears there or in any snapshot row; a schema test asserts the snapshot tables
  contain only allowlisted columns (`tests/test_public_snapshots.py`). Item 42d's fixes (keyed
  photo ids, stops of left-out legs, the transfer reset) run on the same fixtures.

### 6.6 Participant consent for public pages

Each participant controls their own `public_consent` (per trip, covering their name, their notes,
photos and legs; each note and photo also has its own flag). For persons without an account,
the managing user decides (decision D-21, Open question Q-7). Built in item 38: without consent
the person's name and their contributed legs, notes and photos are left out, and so is any leg
of the owner's that only people who didn't agree were on; the owner's own notes and photos need
only their own flag (the owner's name still needs the owner's consent as a participant).
Consent is set only by the person or their managing user, also when a participant row is
created (SQL guards); the trip page lists who agreed and previews the result. Item 39 (D-440)
changes none of this: times, the interactive map and the trimmed ends apply to what consent
already lets through, and a profile picture is always its own user's photo. Item 42d (D-450):
a stop on a leg left out for lack of consent is left out too (where and when that person went
alone); a transfer clears the giver's photo picks.

### 6.7 Honesty notice

Shown at first login and on the privacy page, and acknowledged once (`privacy_notice_ack_at`):
"Privacy here is enforced by the app. The server's operator (Adam) has technical access to the
database and backups and could read anything stored here, including your raw location history."
