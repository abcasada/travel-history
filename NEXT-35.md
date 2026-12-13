# NEXT-35 (item 35, T36 transfers; lane 1, branch item/35)

Status: done (D-360), pending the orchestrator's verification. Fold into NEXT.md at merge, then
delete this file.

- **Built:** trips migration `0015_transfers` (offer columns `summary`, `expires_at`, statuses
  `withdrawn`/`expired`, one pending offer per object; new RLS: offerer and recipient read,
  no direct insert/delete, guarded updates; `app.offer_transfers`, `app.accept_transfer_offers`
  (SECURITY DEFINER, audited `transfer_accept`), `app.transfer_pending`,
  `app.can_receive_transfer`, `app.transfer_recipient_ids`, `app.person_active_account`;
  `app.lock_trips_for_merge` now ignores expired offers; trip/vehicle delete withdraws offers;
  vehicle guards: no merge while offered, `created_by` only via transfer, no handover to an
  account outside an offer (`replace_vehicle_ownership` replaced)). `travel/trips/transfers.py`
  + `transfers_api.py` (`/transfers`, `/transfers/recipients`, `/transfers/accept|decline|withdraw`),
  worker task `trips.notify_transfer_offer` (email, no names), policy `can_offer_trip`,
  `can_offer_vehicle`, `can_receive_transfers`, `can_*_transfer_offer`, `access.transfer`.
  Frontend `src/transfers/` (TransfersPage, OfferForm, IncomingOffers), "Offer…" on the trip
  page, the vehicle page and the bulk bar, offers on the first-login welcome, "Transfers" in
  the account menu; the owners editor refuses a handover to an account and points to Offer….
- **Behaviour change (D-240):** recording a family member with an account as today's owner of a
  vehicle is now refused (422 "… only by accepting a transfer offer"); offer it instead.
- **Apply in dev/prod:** `trips 0015` (`./dev manage migrate`; no data migration; any old
  `transfer_offer` rows (none expected) get `expires_at = now`, i.e. expired).
- **e2e:** new step (dev-member offers an "E2E transfer …" trip to dev-admin on its page,
  dev-admin accepts on /app/transfers, owner checked, trip deleted); `e2e_cleanup` removes the
  answered offers of deleted "E2E transfer …" trips and their audit rows.
- **Open / later:** home periods aren't offered (kind exists); push for offers comes with item
  37's `webpush` channel (same `notify_user` call); no nav badge for waiting offers.
- **Verified in the lane (2026-12-13):** `./dev test-quick` exit 0 (backend 4567 passed, Vitest
  475 passed, type check), `./dev lint` exit 0, `./dev e2e` exit 0 (transfer step green; its
  cleanup removed the answered offer and audit row), `makemigrations --check` clean.
