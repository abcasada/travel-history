# NEXT-38 (item 38, T37 core: public sharing)

Lane 1 (`../travel-history-lanes/38`, branch `item/38`, web 8800, Vite 5180). Work in progress.

## Plan (decisions go in docs/decisions.md as D-420)

- Builder in SQL (SECURITY DEFINER, owner role; `public` migration 0002): `public.public_trip_content(trip, radius)`
  computes the allowlisted content; `app.public_rebuild(trip)`, `app.public_process_queue(radius)`,
  `app.public_preview(trip, radius)` (core editors), status function. travel_app has no grants on any
  `public_*` table; travel_public reads only the three snapshot tables.
- Dirty-marking triggers on trips, legs, stops, places, participants, overrides, notes, media, home periods,
  place hints, persons, users, public profiles -> `public_tripstate` queue + a procrastinate job deferred
  from SQL; periodic sweep (radius / builder version changes). Sharing off, trip delete and owner change
  (transfer) withdraw the snapshot in the same transaction.
- Consent rules: owner's core legs published unless only non-consenting other people were on them;
  contributions (legs, notes, photos) only with the author's participant consent (owner exempt) and the
  item's own flag; photos also need the owner's pick (`public_selected`); names only with consent.
- Privacy zones: every non-rejected home period (and Google HOME hint) of the owner, every participant
  and every contributor, radius `TRAVEL_PRIVACY_ZONE_RADIUS_M` (1000, floor 200); stops inside zones dropped;
  stop labels at town level.
- Renderer: `/t/<slug>`, `/u/<profile>`, `/u/<profile>/<slug>`, `/pm/<uuid>/<size>` on `travel_public`
  (`SET LOCAL ROLE`), cookies stripped, noindex, strict CSP, rate limits; answers only with
  `TRAVEL_PUBLIC_SHARING` on and scope `all` (or a DEBUG dev host).
- API: `GET/PUT /trips/{id}/sharing`, `GET /trips/{id}/sharing/preview`, `PUT /trips/{id}/sharing/photos`,
  `GET/PUT /public-profile`; `access.share`. Frontend: sharing section on the trip page with preview.

## Status

- Done and committed: public 0002 (builder, triggers, guards), db_privileges, settings, renderer, API,
  policy (`can_share_trip`, `access.share`), matrix rows, backend tests (test_public_snapshots,
  test_public_pages, permissions/test_public_sharing_api), frontend SharingSection + Vitest, OpenAPI.
- Next: e2e (share a SYNTHETIC trip unlisted, open anonymously, check sentinels, clean up), compose/env
  (TRAVEL_PUBLIC_SHARING, TRAVEL_PRIVACY_ZONE_RADIUS_M), docs, quick suite.
