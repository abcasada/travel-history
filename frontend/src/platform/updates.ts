/**
 * Service worker registration and the update flow (D-130).
 *
 * The worker precaches the app shell only (vite.config.ts) and waits when a new version
 * arrives ("prompt" mode), so a running page keeps the old version's lazily loaded chunks.
 * The new version is taken at once if nobody has touched the page yet (a fresh launch: nothing
 * to lose); otherwise a banner offers "Reload", so a half-typed form is never thrown away.
 * Another tab that took the update makes this one reload too, under the same rule.
 */

import { useSyncExternalStore } from "react";
import type { RegisterSWOptions } from "vite-plugin-pwa/types";

export type UpdateState = "none" | "ready";
type Register = (options: RegisterSWOptions) => (reloadPage?: boolean) => Promise<void>;

/** How often a long-running page asks for a new version, and the least time between asks. */
export const UPDATE_CHECK_MS = 60 * 60 * 1000;
export const UPDATE_RECHECK_MIN_MS = 10 * 60 * 1000;

let state: UpdateState = "none";
let interacted = false;
let requested = false;
let swapped = false;
let skipWaiting: (() => Promise<void>) | null = null;
let reload: () => void = () => window.location.reload();
const listeners = new Set<() => void>();

function setState(next: UpdateState) {
  state = next;
  for (const listener of listeners) listener();
}

export function startServiceWorker(register: Register, win: Window = window): void {
  const markInteracted = () => {
    interacted = true;
  };
  for (const type of ["pointerdown", "keydown"]) {
    win.addEventListener(type, markInteracted, { once: true, capture: true });
  }
  skipWaiting = register({
    onNeedRefresh() {
      if (interacted) setState("ready");
      else applyUpdate();
    },
    // The new worker took control (asked here or in another tab): this page's chunks may be gone.
    onNeedReload() {
      swapped = true;
      if (requested || !interacted) reload();
      else setState("ready");
    },
    onRegisteredSW(_url, registration) {
      if (!registration) return;
      let lastCheck = Date.now();
      const check = () => {
        lastCheck = Date.now();
        // Offline or the server is down: the next check tries again.
        registration.update().catch(() => {});
      };
      win.setInterval(check, UPDATE_CHECK_MS);
      win.document.addEventListener("visibilitychange", () => {
        if (
          win.document.visibilityState === "visible" &&
          Date.now() - lastCheck > UPDATE_RECHECK_MIN_MS
        ) {
          check();
        }
      });
    },
  });
}

/** Take the waiting version now: the worker skips waiting and the page reloads when it controls. */
export function applyUpdate(): void {
  requested = true;
  if (swapped || !skipWaiting) {
    reload();
    return;
  }
  void skipWaiting();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function updateState(): UpdateState {
  return state;
}

export function useUpdateState(): UpdateState {
  return useSyncExternalStore(subscribe, updateState, () => "none");
}

export function resetUpdatesForTests(reloadPage: () => void) {
  state = "none";
  interacted = false;
  requested = false;
  swapped = false;
  skipWaiting = null;
  reload = reloadPage;
}
