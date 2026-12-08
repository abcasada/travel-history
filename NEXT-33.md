# NEXT-33 (item 33, T34: roles and contributions in the UI; D-300)

Lane 1, branch `item/33`. Fold into NEXT.md at merge, then delete this file.

## Done
- **Permissions block:** `TripOut.access` (list, detail, bulk answer) = `policy.trip_access`
  (`edit`, `delete`, `contribute`, `add_leg`, `edit_people`, `edit_stops`, `reorder_legs`,
  `set_cover`, `set_my_legs`, `review_flags`, `read_only`). New policy helpers:
  `participating_trip_ids`, `can_set_trip_cover` (the cover endpoint uses it),
  `can_set_own_leg_participation`; `on_trip=` keyword on `is_trip_participant`,
  `can_view_trip`, `can_edit_trip_core`, `can_contribute`, `new_leg_kind` (batch lists).
  OpenAPI + client regenerated.
- **Viewer-owners are read-only** (trips 0013, applied in the lane only): `app.can_edit_trip_core`,
  `app.can_delete_left_contribution`, `trip_update`, `trip_delete` need `app.can_create()`;
  policy agrees. The main dev DB needs `./dev manage migrate` after the merge.
- **UI:** trip page (read-only explanation, `review_flags` link, `edit_people`, `set_my_legs`,
  leg "added by" when not the owner), edit page sections by flag, bulk bar names blocked trips
  with "Leave them out" (digits open the panel instead of sending; `e` only with `edit`),
  route page uses `leg.can_edit` alone, note/photo public consent for their author,
  ParticipantsEditor without the role check.
- **Tests:** `backend/tests/permissions/test_trip_access.py`; `frontend/src/trips/TripRoles.test.tsx`
  (owner, participant Member, participant Viewer, other family member, Admin, Viewer-owner),
  bulk blocked-trips test, note/photo consent tests, `leaveOut` unit test. e2e step "Roles and
  contributions" (dev-member contributes on dev-admin's trip; deleted at the end).
- Docs: permissions.md §6.3 notes + §6.4 trip row, frontend-patterns.md §4, phases.md 8.2,
  PLAN.md D-300 line, decisions.md D-300.

## Results
- 2026-12-08 in the lane: `./dev test-quick` exit 0 (backend 3993 passed, 35 deselected;
  frontend 434 passed, typecheck clean), `./dev lint` exit 0, `./dev e2e` exit 0 (`ok: true`,
  no unexpected console errors; screenshots `participant-trip.png`,
  `owner-sees-contributions.png`).

## Open / for later
- GPS track contributions (`/trips/{id}/tracks`) and photo captions have API but no UI.
- The review queue needed no change: candidates and flags are owner-only by design (D-200).
- Create buttons still check `me.role !== "viewer"` (documented exception; `/me` has no
  permissions block). If more account-level rules appear, add one to `MeOut` from the policy.

## For item 34 (merge tool)
- Merge is "if owner of the surviving trip" (§6.3 row): add a policy function
  (`can_merge_trips(user, survivor, other)`) and, if the UI needs it per trip, a flag in
  `policy.trip_access` (and a column in `test_trip_access.py` `FLAGS`/`FAMILY_TRIP`, and in
  `frontend/src/test/trips.ts` `ACCESS`) rather than a client check. Viewer-owners can't merge
  (core edit needs `can_create` now). Contributed legs, notes, photos and tags keep their
  authors when moved; Q-16's "left" test applies on the survivor afterwards.

## For item 35 (transfers)
- A transfer changes `trip.owner`; `trip_update` now needs `app.can_create()` for the owner, so
  the SECURITY DEFINER accept must not rely on the caller's update rights (it runs as the owner
  role anyway). A Viewer-owner's trips are frozen until transferred or the owner is a Member
  again: transfers are the way out (worth a line in the transfer UI). After a transfer,
  `access` follows automatically (it's computed per request); the old owner becomes an
  ordinary participant only if their person is on the trip.
- Vehicles: see the existing NEXT.md note (no transfer flow; `transfer_offer.kind = vehicle`).
