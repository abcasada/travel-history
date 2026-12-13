# NEXT-42b

Item 42b [H]: delta-review fixes, part 1 (docs/review/2026-12-13-delta.md). Decision D-400
(renumber at merge if taken).

## Done

- D-2: flight re-imports flag only the importer's own trips; others counted as
  `grouping.not_your_trip` (shown on /app/imports); the giver's stale links stay; records, flags
  and grouping commit in one transaction.
- M-1: vehicles 0004 refuses a future ownership period naming another account's person (replace
  function and the direct-write guard). Migration to apply at merge: `vehicles.0004_future_handover`.
- M-2: the photo sweep takes each trip's `trips_merge:<id>` lock (try, never waits) and skips a
  trip a merge holds (`trips_skipped` in its summary).
- M-3: the dev copy prunes upload tokens (and their upload sessions), push subscriptions, unused
  invites, allowlist entries and access requests; lists the allowlist; verification SQL and
  `scripts/import-from-dev-test.sh` updated (ran it directly from the lane: passed).
- M-4: go-live.md lost-phone runbook revokes the companion on Upload devices.
- M-5: `/invite/<token>` gets the 16 KiB form limit.
- M-10: push-sw.js normalises the path before the `/app/` check.

## Left for 42c (needs `accounts`, lane 2's footprint)

- M-4's second half: `deactivate_account` should print the live upload tokens beside the
  tracker tokens (`travel/accounts/handover.py` `live_tokens`, the command's output).

## Notes for the merge

- No API schema change: OpenAPI and the client were not regenerated.
- 44b adds trips 0016; vehicles 0004 depends only on trips 0015, so no conflict.
- Lane results at 009cac5: `./dev test-quick` 4808 + 499 passed, `./dev lint` clean, `./dev e2e`
  passed; `scripts/import-from-dev-test.sh` passed.
