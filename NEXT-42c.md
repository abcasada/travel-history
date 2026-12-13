# NEXT-42c

Item 42c [H]: delta-review fixes, part 2 (docs/review/2026-12-13-delta.md). Decision D-410
(renumber at merge if taken).

## Done

- D-1: the confirm hook and the nightly backfill queue a map match only when the leg's GPS line
  was made by the points owner (`current_route.created_by`); a transferred trip's line is left.
  `GET /legs/{id}/routes/match` gains `gps_line_from_other`; the leg says why it isn't matched
  automatically and keeps "Match to roads".
- M-4 (second half): `deactivate_account` lists live upload tokens (id, name, prefix) and push
  subscriptions; `--revoke-devices` revokes all tracker and upload tokens and deletes push
  subscriptions (refused with `--reactivate`; open uploads end after the commit).
- M-6: no `transfer` RLS context (`SYSTEM_CONTEXTS`, core 0004 guards).
- M-7: Valhalla requests through `providers._valhalla_request` (no env proxies, no redirects);
  production refuses a `VALHALLA_URL` other than the compose service or a private IP.
- M-8: `ApiNoStoreMiddleware`: `Cache-Control: private, no-store` on `/api/` answers that set
  none (photo files and tiles keep theirs); required in production.
- M-9: core 0005, `app.can_view_purpose` uses `app.can_view_trip`.
- D-390's note: trips 0017 closes `trips_trip` to the upload-token context; the photo path uses
  `app.upload_token_photo_limit(trip)` (one integer). `create_session` now takes
  `(owner_id, trip_id, photo_limit, size, …)`; `policy.can_add_photos_with_token` takes a trip id.

## Notes for the merge

- Migrations to apply at merge: `core.0004_no_transfer_context`,
  `core.0005_purpose_follows_can_view_trip`, `trips.0017_token_trip_closed`.
- API changed (one field): OpenAPI and the client regenerated.
- Production: the server now refuses to start unless `VALHALLA_URL` is `http://valhalla:8002`
  (the default) or a private address. Check the production `.env` before the next deploy if it
  sets `VALHALLA_URL` to anything else.

## Test results (lane 1)

See the end of this file (filled in after the runs).
