# NEXT-46b (lane 2, item/46b): Tauri desktop wrapper

Status: done, all checks green (results at the end).

## What landed (D-470)

- `desktop/`: `core` (plain Rust rules: server address, navigation, origin guard,
  watched-folder scope, save names, settings; 26 unit tests) and `app` (Tauri 2.12.7 shell:
  window, Travel/Edit menu, 12 commands, folder poller), `ui/` (setup page only), `docker/`
  (pinned Rust 1.99.1 + WebKitGTK + Tauri CLI 2.12.6), `smoke/` (Xvfb start-up check).
  Cargo.lock committed; app icons generated from the PWA's 512 px icon.
- `./dev desktop build|test|check|smoke|fmt|cargo|image|clean` (scripts/desktop.sh). Build:
  `var/desktop/target/release/bundle/deb/Travel History_0.1.0_amd64.deb` (3.0 MiB).
- Frontend: `platform/desktop.ts` (bridge, detection by Tauri's injected internals);
  `files` (native save dialog, watched folder API, a lazy Blob for the uploader), `install`
  ("installed"), `notifications` (`desktop` support, `notifyHere`), `shortcuts` (global
  shortcut toggle). UI: Raw history's Watched folder section, `DesktopEntry` in the account
  menu and the Me tab. Nothing changes in a browser.
- Docs: docs/desktop.md (Adam's install and first run, Windows/macOS notes), android-desktop.md
  §19.2 as built + threat notes, threat-model.md row, decisions.md D-470, PLAN.md line + Q-22,
  phases.md, ui.md, resource-budget.md §21.12, facts register (Tauri rows).

## For the orchestrator

- **CLAUDE.md "Commands" line not added:** an agent's brief can't authorise a CLAUDE.md change,
  so please add it at merge (or ask Adam). Proposed line, after `./dev restore-test`:
  "- `./dev desktop build|test` — the Tauri desktop wrapper in a pinned Rust container: Linux
  `.deb` in `var/desktop/target/release/bundle/deb/`, unit tests (docs/desktop.md)"
- **Image:** `travel-history-desktop:e56147fa7319` (2.6 GB) is built; lanes share it by
  Dockerfile hash. A Dockerfile change rebuilds (22 min cold: the CLI compile).
- **var/desktop/** in this lane holds 3 GB (crates + targets): `./dev lane rm` deletes it.
- **Found and avoided:** tauri-plugin-dialog's page script makes `window.confirm` return a
  Promise (always truthy), so every "Delete …?" would go ahead unasked; the plugin isn't used
  (rfd directly). Worth knowing for any future Tauri work.
- **Verified by hand in a container** (not automated: clicks at fixed positions): setup page,
  address check, restart, Sign in via the mock provider in the window, map renders, watched
  folder listed and imported end to end. `./dev desktop smoke` automates only the start-up part.
- **Not done (documented):** Windows build (cargo-xwin downloads MSVC CRT/SDK under Microsoft's
  licence; a several-GB image), macOS (needs a Mac), AppImage (bundler downloads linuxdeploy
  unpinned), a shell auto-updater (Q-22: needs Adam's signing key and an update host).
- **For Adam (To-do page):** install the .deb on his Linux desktop and try docs/desktop.md's
  first run; answer Q-22.

## Results (2026-12-14, lane 2)

- `./dev test-quick`: 5122 passed (35 deselected) + Vitest 534 passed, EXIT=0.
- `./dev lint`: EXIT=0. `./dev e2e`: EXIT=0 (PWA check ok: the PWA is unchanged).
- `./dev desktop test`: 26 passed, clippy and rustfmt clean; `./dev desktop check`: clean;
  `./dev desktop build`: the .deb; `./dev desktop smoke`: setup ok, server ok.

