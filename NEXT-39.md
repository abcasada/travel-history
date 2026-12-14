# NEXT-39 (item 39, T37 polish: public profiles and page polish)

Lane 1 (`../travel-history-lanes/39`, branch `item/39`, web 8800, Vite 5180). D-440 (renumber at
merge if taken).

## What was built

- **Migrations:** accounts 0011 (`PublicProfile.allow_indexing`, `indexing_allowed_at`);
  public 0003 (profile snapshot `avatar_id`, `avatar_path`, `indexable`;
  `public_publicsettings.trim_key`, 32 random bytes made by the database; builder version 2:
  `public.public_trip_content` and `public.public_build_profile` replaced, new helpers
  `public.public_trim_key/_trim_m/_trim_ends`; guards `app.public_guard_trip_times`,
  `app.public_guard_profile_avatar`; trigger `media_avatar_changed`). Reversible (tested:
  migrate public 0002 and back).
- **Builder:** every line end on a zone edge trimmed a further 100-300 m (HMAC of trip, leg,
  piece, end with `trim_key`; stable across rebuilds); stops carry `arrive_time`/`depart_time`
  only with `public_show_times`; the profile snapshot carries the picture (owner's own photo's
  stripped thumbnail, keyed id) and `indexable`.
- **API:** `setTripSharing` `show_times` (+ `TripSharingOut.show_times`); preview stops'
  times; profile `bio`, `avatar_media_id`, `allow_indexing`, `indexing_allowed_at`;
  `policy.can_use_as_avatar` (added after `can_manage_public_profile`, not in the import
  section).
- **Renderer:** `/t/<slug>/map` (GeoJSON lines + mode), `/pm/<id>/avatar`, robots per profile
  opt-in (`index, follow, noarchive` on `/u/` pages only), trip page loads the map bundle from
  the Vite manifest (`travel/public/assets.py`) with a per-page CSP (`trip_csp`), the SVG as
  fallback; `BASEMAP_ORIGIN` in settings (also used by `SECURE_CSP`).
- **Frontend:** `src/public/map.ts` (second Vite entry `publicmap`, `build.manifest: true`);
  SharingSection: "Show times" box, profile bio, picture (own photos on the trip, or the current
  one), indexing box; Vitest `src/public/map.test.ts` and new SharingSection cases.
- **Tests:** leak test now covers bio (escaped), the picture (a metadata-laden JPEG's
  re-encode), the map data, times while off; trim tests (bounds, stable and keyed, short pieces
  dropped, far ends untouched); map/CSP/indexing page tests; per-actor API + SQL for profile
  fields and times; matrix row `show_times_on_alice_public_trip`.
- **e2e:** smoke's sharing block draws a route and waits for the anonymous map
  (`#public-map[data-state=ready]`); `pwa.mjs` checks the production build's map under the
  strict CSP with no violation (`out/pwa-public-map.png`); both delete their trips.
- **Docs:** D-440, PLAN line + Q-11 note, permissions §6.3 rows/notes, §6.5, §6.6, api.md,
  data-model §5.9, threat-model (remaining limit), phases 8.5 ✅, go-live (profiles, indexing).

## Results (lane 1, 2026-12-14)

- `./dev test-quick`: backend 5071 passed, 1 failed:
  `test_routing_api.py::test_busy_fallback_answers_503_with_retry_after` (a timing test
  outside this item; its file reran clean, 25/25); frontend 73 files / 516 Vitest + tsc, EXIT=0.
- `./dev lint`: EXIT=0. `./dev e2e`: EXIT=0 (smoke incl. the anonymous public map, access,
  PWA incl. the production-build map with no CSP violation; e2e/out/public-trip.png,
  e2e/out/pwa-public-map.png). The SYNTHETIC trips are deleted by the scripts.

## For the merge

- New migrations: accounts 0011 (after 0010), public 0003 (after public 0002, accounts 0011).
  If 43i adds an accounts migration, renumber one of them and fix public 0003's dependency.
- `core/policy.py`: one function added mid-file (no import changes); 43i edits the import
  section only.
- Regenerate openapi.json and the client after the rebase if 43i changed the API.
- After merging: `./dev up` migrates; post-migrate queues every snapshot for builder v2 (no
  real public trips in dev). The SPA build now emits `.vite/manifest.json` and a `publicmap`
  entry; the production image needs nothing else (WhiteNoise serves `/app/assets/`).

## Delta-review step (for the orchestrator's checklist)

- Item 39 (D-440, accounts 0011, public 0003): the trim (`public.public_trim_ends`: only ends
  within 1e-7° of a zone, geography `ST_LineSubstring`, key never readable by `travel_app` or
  `travel_public`); the picture (guard under the caller's RLS, builder re-checks author and
  `source = 'local'`, keyed `avatar_id`, `/pm/<id>/avatar` reads only the profile snapshot);
  times (`app.public_guard_trip_times`; stops only, exact only); the trip page's CSP
  (`trip_csp`: `script-src 'self'`, no unsafe in production; the DEBUG-only Vite fallback
  relaxes styles and ws:) and the map bundle path from the manifest (no user input reaches it);
  `/t/<slug>/map` (snapshot geometry and a mode from the fixed list only); indexing (`/t/`, map
  data, photos always noindex). Open suggestion: key `PublicMediaFile` ids like `avatar_id`
  (item 38 derives them with md5 of slug and photo id).
