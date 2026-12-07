# NEXT-43f (lane 1, branch item/43f)

Item 43f [M]: make flaky waits deterministic. D-260 (testTimeout 15 s, findBy 3 s; isolated
e2e browser network).

## Root causes and fixes

- **Vitest MobileShell "Me page … layout"**: the desktop shell is a `React.lazy` chunk whose
  first import (a big module graph) happened inside findBy's 1 s; measured up to ~540 ms in a
  loaded full suite (25 ms alone). Loaders are exported (`loadDesktopShell`, `loadRouteEditor`,
  `loadRouteEditorLayer`) and `frontend/src/test/lazy.ts` preloads them in `beforeAll` for
  App, AppStatus, MobileShell, LegRoutePage and RouteEditorRecheck tests. No app race.
- **PhotosSection upload test** (coordinator add): the upload's status poll slept a real 1 s,
  racing findBy's 1 s. `photoPolling.ms` (chunkedUpload.ts) is 0 in that file and the stubbed
  poll answer is gated until the test has seen "processing…". The first test of the file
  (cold trip-page render, ~0.9 s idle) also brushed 1 s.
- **TripListBulk** (coordinator add): the Show-more test renders 200 rows twice (~2.5 s idle),
  over Vitest's 5 s test limit under load. Global `testTimeout` 15 s (vite.config.ts) and
  Testing Library `asyncUtilTimeout` 3 s (test/setup.ts): both end as soon as the condition
  holds, so they only matter on a loaded host. DistanceStats waits for the 400 ms debounced
  preference save by `SAVE_DELAY_MS + 1000` (exported from usePreference.ts).
- **e2e**: two causes. (1) The history map slept a fixed 4 s before requiring tile requests;
  tiles come only after MapLibre loads the hosted OpenFreeMap style (measured 5.75 s in one
  run). Now `until(...)` polls for the first tile and coverage answers (60 s bound);
  `historyTilesMs` is in the final line. (2) Chrome on the host network fails in-flight
  requests with ERR_NETWORK_CHANGED whenever any container starts/stops (reproduced: 3 of 3
  runs failed while another loop started containers). On a localhost stack (all lanes)
  `./dev e2e` now runs Chrome on the stack's egress network with `e2e/forward.mjs` serving the
  same 127.0.0.1 ports in its namespace (vite, web, oidc, mail, web+6 for the PWA check); the
  test scripts share that namespace. Main checkout (LAN host) keeps host networking.
  `./dev lane rm` also removes the forwarder container. The 14a-2 "console 401" was the benign
  signed-out /me probe. e2e now also logs requests that failed with no answer.

## For the orchestrator at merge

- Nothing to run. Lane 2 (24) still uses host-network Chrome until it rebases onto this; its
  e2e can still break while other containers start.
- One isolated run logged an unexplained `ERR_EMPTY_RESPONSE` console line (not a failure);
  the new requestfailed log names it next time (the 5 proof runs logged none).

## Proof (2026-12-07)

- Vitest: shells, App, PhotosSection, TripListBulk, DistanceStats, LegRoutePage and
  RouteEditorRecheck files, 30 runs under backend-test load and container churn: 30/30.
- `./dev e2e` (isolated browser): 5/5 while other containers started; historyTilesMs
  2.1–6.8 s (the old fixed 4 s was too short in 2 of 5). Host-network Chrome under the same
  churn: 0/3.
- `./dev test-quick` exit 0 (3869 + 408 passed); `./dev lint` exit 0.
