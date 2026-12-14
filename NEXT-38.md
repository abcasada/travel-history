# NEXT-38 (item 38, T37 core: public sharing)

Lane 1 (`../travel-history-lanes/38`, branch `item/38`, web 8800, Vite 5180). D-420 (renumber at
merge if taken).

## What was built

- `public` migration 0002: snapshot tables rebuilt with their final allowlist (none held a row),
  private `public_publictripstate` (queue + build record) and `public_publicsettings` (radius);
  the SQL builder (owner role; `public.public_trip_content`, `public.public_build_trip`), entry
  points `app.public_rebuild`, `app.public_process_queue`, `app.public_queue_stale`,
  `app.public_preview`, `app.public_status`, `app.set_public_photos`; dirty-marking triggers on
  trips, legs, stops, places, participants, leg overrides, notes, tracks, media, home periods,
  place hints, persons, users, public profiles (they defer `public.build_snapshots` with
  Procrastinate's SQL `procrastinate_defer_jobs_v1`); guards (owner-only publish, transfer
  withdraws to `family` + new slug, consent on participant insert, owner-only photo pick).
- `db_privileges`: `travel_app` has no privilege on any `public_*` table.
- Settings: `TRAVEL_PUBLIC_SHARING` (default on unless production), `TRAVEL_PRIVACY_ZONE_RADIUS_M`
  (1000, ≥ 200; copied into the DB by a post-migrate hook, which also queues stale snapshots),
  `PUBLIC_PAGE_RATE_PER_IP` / `PUBLIC_MEDIA_RATE_PER_IP`; `PublicPagesMiddleware` (cookies stripped
  on `/t/ /u/ /pm/`); compose + `.env.example` + `.env.prod.example` (sharing off in production).
- Renderer `travel/public/{views,urls,svg}.py` + templates; API `travel/public/api.py`
  (`setTripSharing`, `getPublicPreview`, `setPublicPhotos`, `getPublicProfile`,
  `setPublicProfile`); `TripSharingOut` reshaped; `access.share`; PATCH no longer takes the
  public/privacy-zone fields; Vite proxies `/t/ /u/ /pm/` in dev.
- Frontend: `trips/SharingSection.tsx` (mode, link + copy, status, who agreed, photo picks,
  profile form, preview with an SVG of the published lines).
- Tests: `tests/test_public_snapshots.py`, `tests/test_public_pages.py`,
  `tests/permissions/test_public_sharing_api.py`, matrix rows, updated trips/access tests,
  `trips/SharingSection.test.tsx`; e2e block in `e2e/smoke.mjs`.

## Results (lane 1, 2026-12-14)

- `./dev test-quick`: EXIT=0 (5011 backend passed, 35 deselected; 72 files / 508 Vitest + tsc).
- `./dev lint`: clean. `./dev e2e`: EXIT=0 (smoke incl. the public-sharing block, access, PWA);
  a first run failed only in access.mjs because I edited a backend file mid-run (runserver
  reload), the rerun was clean. Screenshots: e2e/out/sharing.png, e2e/out/public-trip.png.
- Test probes in tests/permissions/urls.py moved from /t/ to /icons/ (public pages drop cookies).

## For the merge

- Migration `public` 0002 depends on trips 0017, history 0016, media 0005, accounts 0009, geo
  0006; it adds triggers on `history_homeperiod`, `history_placehint`, `accounts_user`,
  `accounts_person`, `accounts_publicprofile` (SQL only; no file in `history`/`accounts` changed).
  If 44c adds history/accounts migrations, no conflict expected.
- After merging: regenerate openapi.json and the client if 44c changed the API; apply
  `public` 0002 in dev (`./dev up` migrates). Real dev data has no public trips, so nothing is
  built; the dev `.env` needs no change (sharing defaults on in development).

## Seams for item 39

- Profile polish: `accounts.PublicProfile.bio`/`avatar` exist; the builder copies `bio` already,
  no avatar (`PUBLIC_PROFILE_FIELDS`); no bio field in the API/UI yet.
- Interactive public map: the page draws `travel/public/svg.py`; a MapLibre map needs a separate
  bundle and a CSP allowing the tile host.
- Times (`public_show_times`) unused; indexing (noindex everywhere); privacy-zone centre jitter
  (known limit in threat-model.md).
- Changing the builder's rules: a new migration replacing `public.public_trip_content`, bumping
  `public.public_builder_version()`; `migrate`'s post-migrate hook re-queues every snapshot.

## Delta-review step (for the orchestrator's checklist)

- Item 38 (D-420, `public` 0002): review the SQL builder's allowlist against §6.5 (every column it
  writes, the leg/note/photo consent rules, zones from every connected person, clip after
  simplify), the SECURITY DEFINER entry points (`app.public_*`, `app.set_public_photos`: only ids
  in, nothing private out except the preview's core-editor check), the dirty-marking triggers
  (every source covered; `procrastinate_defer_jobs_v1` inside user transactions), the guards
  (`app.public_guard_trip`, participant consent on insert, `public_selected`), `db_privileges`
  (no `public_*` for `travel_app`), the renderer (`SET LOCAL ROLE travel_public` in a rolled-back
  transaction, cookie stripping, CSP/noindex/rate limits, `pages_on`), and the exposure rule
  (only `TRAVEL_PUBLIC_SHARING` + scope `all`, or a DEBUG dev host).
