# NEXT-43e (lane 2, branch item/43e)

- Mechanism done and committed: `frontend/src/auth/unsaved.ts` (registry, `useUnsavedInput`),
  `recheck.ts` hold states (held/ended), `apiFetch` wiring, AuthGate/QueryState keep the page,
  AppStatus notice with "Sign in again in a new tab"; every editor registers. Vitest green.
- In progress: `e2e/recheck.mjs` steps 3 (edit survives a due re-check) and 4 (past the grace),
  then docs (auth.md, frontend-patterns.md, development.md, decisions D-131, PLAN.md line),
  then test-quick, lint, e2e, e2e --recheck (needs OIDC_SESSION_RECHECK_SECONDS=15 in the lane
  .env only while it runs).
