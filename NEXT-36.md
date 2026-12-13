# NEXT-36 (item 36, T33 core: request access; lane 2, branch item/36)

Handoff for the orchestrator. Overwrite, don't append.

## State (in progress)

- Done and committed: backend (public form `/request-access` with Turnstile, per-IP and
  per-email limits, honeypot, generic thanks after a time floor; admin API under
  `/api/v1/admin/*` with fresh re-auth; `IdentityProvisioner` stub/manual; `notify` adapter with
  `email`; worker tasks; accounts 0007).
- Next: tests (backend + permissions), OpenAPI/client, SPA admin pages + first-login welcome,
  e2e, docs, quick suite/lint/e2e.
