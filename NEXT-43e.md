# NEXT-43e (lane 2, branch item/43e)

Item 43e [H] done: forms with unsaved input hold the hourly re-check redirect (D-131).

- **Mechanism:** `frontend/src/auth/unsaved.ts` (registry, `useUnsavedInput`, `changed`);
  `auth/recheck.ts` decides (`handleRecheck`, `noteAnswered`, hold "held"/"ended",
  `useRecheckHold`); `apiFetch` calls them; AuthGate and `QueryState` keep loaded data through a
  refetch refused by the re-check; `shells/AppStatus.tsx` shows the notice with "Sign in again in
  a new tab". Every editor registers with one line (list in D-131). No backend or API change.
- **Tests:** Vitest `auth/unsaved.test.tsx`, `trips/TripEditRecheck.test.tsx`,
  `routing/RouteEditorRecheck.test.tsx`; `./dev e2e --recheck` steps 3–4 (needs
  `OIDC_SESSION_RECHECK_SECONDS=15` in the lane `.env` while it runs; removed again here).
- **Docs:** decisions.md D-131 + PLAN.md line, auth.md §7.2, frontend-patterns.md §3–§4,
  development.md (the e2e --recheck paragraph).
- **At merge:** renumber D-131 if taken. Item 11 also edits `LegsEditor.tsx` and `inputs.tsx`;
  43e's changes there are one `useUnsavedInput` line per component (LegForm keeps its initial
  values in `loaded`). New editors should call `useUnsavedInput` (frontend-patterns.md).
