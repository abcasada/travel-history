# NEXT-23 (item 23, T21 vehicles; lane 1, branch item/23)

Status: done (D-240). Fold into NEXT.md at merge, then delete this file.

- **Built:** `backend/travel/vehicles/` services + API (`GET/POST /vehicles`, `GET/PATCH/DELETE
  /vehicles/{id}`, `PUT /vehicles/{id}/ownership`, `GET /vehicles/match`, `POST /vehicles/merge`,
  `POST /vehicles/quick-rental`); migration `vehicles/0003_vehicle_api` (plate match, whole-history
  replace, merge, delete guard, owner-person guard; all in schema `app`); policy functions
  `can_create_vehicle`, `can_merge_vehicles`, `can_delete_vehicle`, `can_check_vehicle_plate`;
  stats `by_vehicle` folding (merged → target, unseen → one `vehicle_id: null` row); trips' leg
  service maps a merged vehicle to its target. Frontend `src/vehicles/`, leg vehicle picker,
  trip page "In <vehicle>", `?vehicle=` trip filter, stats rows link to the vehicle page.
- **Merge note:** `VehicleDistanceOut.vehicle_id` is now nullable (OpenAPI + client regenerated).
  The api changes need the usual regenerate after rebasing on item 19 (L-4).
- **Apply in dev/prod:** `vehicles 0003` (dev: `./dev manage migrate` after merge; no data
  migration; existing vehicles keep their rows).
- **For item 35 (transfers):** vehicles have no transfer flow yet. Today the managing user is the
  current owner person's account, else `created_by`; recording a family member as today's owner
  hands the vehicle over at once (UI warns). A vehicle transfer offer (`transfer_offer.kind =
  vehicle`) should change `created_by` (the fallback manager, for vehicles whose owner has no
  account) through a SECURITY DEFINER accept, and may want to replace the instant handover with
  an offer the new owner accepts (then `app.replace_vehicle_ownership` would refuse a period
  naming another account as today's owner unless an accepted offer exists). Merge is audited in
  `accounts_auditlog` (`vehicle_merge`, moved leg ids, replaced history): a transfer accept should
  write a similar row. `app.merge_vehicle` / `replace_vehicle_ownership` check `can_manage_vehicle`
  at the start: reuse that pattern for the accept.
- **Open / later:** no undo button for a merge (manual from the audit row); vehicle photos (the
  `photo` column) have no upload UI yet (item 31's pipeline is trip-only); the vehicles page isn't
  on the mobile tabs (D-150), reachable by link (trip page, stats).
- **Verified in the lane (2026-12-07):** `./dev test-quick` exit 0 (backend 3826 passed, Vitest
  368 passed, type check), `./dev lint` exit 0, `./dev e2e` exit 0 (adds a vehicle, picks it on the
  routed leg, opens it from the stats' By vehicle row, deletes it after the trip).
