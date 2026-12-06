# NEXT-32a (item 32a, T30 PWA polish) — fold into NEXT.md at merge

- **Done:** manifest (id, lang, icons any + maskable), iOS meta tags, service worker precaches the shell only (no runtime caching; scope /app/), offline screen + offline pill, prompt-mode updates (applied at launch if untouched, else a Reload banner; hourly/visibility checks), "Install app" / iOS hint in the account menu. Adapters in `frontend/src/platform/{install,updates,network}.ts`. D-130 (renumber at merge if taken).
- **No backend or API change.** Production's first deploy after this: pages running the old autoUpdate worker keep it until all tabs close, then switch (one time).
- **e2e:** `./dev e2e` now ends with a PWA check (`scripts/e2e-pwa.sh`, `e2e/pwa.mjs`): builds the SPA and serves it from a one-off dev `web` container on web port + 6 (main checkout 8786, lane 2 8816). `--no-pwa` skips it.
- **For Adam:** the real-device install test over `ssh -N -L 8784:127.0.0.1:8784` after a production deploy that includes 32a (docs/pwa.md "Testing on real devices"). iOS sign-in over the forward loops (Safari drops Secure cookies on http://localhost); the full iOS test waits for go-live HTTPS.
- **Seen, not ours:** the smoke test's route-editor step failed once on a network blip (OpenFreeMap fetch, ERR_NETWORK_CHANGED); a TripEditPage Vitest timed out once under load (passes alone).
