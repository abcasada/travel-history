/**
 * The hourly provider re-check (D-108, D-120; docs/design/auth.md §7.2). When the server signs a
 * request out because the sign-in provider hasn't vouched for the session recently, its 401
 * carries this exact sentence (backend `travel.accounts.sessions.DUE_DETAIL`). For a grace after
 * that, writes still go through (D-122), so this comes from a read unless the grace is over. The SPA then goes straight back
 * through sign-in, which Authentik answers without asking while its own session lasts, and the
 * callback returns to the same page. Any other 401 (a real sign-out, an account removed from the
 * group) keeps the Sign in screen.
 *
 * Loop guard: at most one automatic redirect per minute per tab. If the provider's answer doesn't
 * produce a session that lasts (a misconfigured re-check, a clock problem), the second 401 within
 * the minute shows the Sign in screen instead of bouncing forever. Without session storage (a
 * private window that blocks it) there is no guard, so there is no automatic redirect either.
 *
 * Unsaved input holds the redirect (D-131): while any editor has some (unsaved.ts), a re-check
 * 401 leaves the page alone and says so ("held"); the server still takes the save during its
 * grace (D-122), and once the input is saved or discarded the redirect happens. A write refused
 * the same way means the grace is over and the session has ended ("ended"): the input stays and
 * the notice offers sign-in in a new tab, after which the save works here. A read answered
 * (refused all through the grace) or, once ended, any answer means the session is fresh again.
 */
import { useSyncExternalStore } from "react";
import { signInUrl } from "../api/client";
import { hasUnsavedInput, onUnsavedCleared } from "./unsaved";

export const RECHECK_DETAIL =
  "sign in again: the session needs a fresh check with the sign-in provider";
export const RECHECK_MIN_INTERVAL_MS = 60_000;
const STORAGE_KEY = "travel.recheckRedirectAt";

let redirecting = false;
/** The loop guard (or a browser without session storage) turned an automatic redirect down. */
let refused = false;
let assign = (url: string) => window.location.assign(url);

/** "held": a re-check is due and waits for unsaved input; "ended": a save met it after the grace. */
export type RecheckHold = "none" | "held" | "ended";
let hold: RecheckHold = "none";
const holdListeners = new Set<() => void>();
const WRITES = new Set(["POST", "PUT", "PATCH", "DELETE"]);

function setHold(next: RecheckHold) {
  if (hold === next) return;
  hold = next;
  for (const listener of [...holdListeners]) listener();
}

onUnsavedCleared(() => {
  if (hold === "none") return;
  redirectForRecheck();
  setHold("none");
});

/** True when a response is the server's "fresh provider check" 401. */
export function isRecheckResponse(status: number, body: unknown): boolean {
  return (
    status === 401 &&
    typeof body === "object" &&
    body !== null &&
    (body as { detail?: unknown }).detail === RECHECK_DETAIL
  );
}

export type RecheckDeps = {
  now?: () => number;
  storage?: () => Storage;
  navigate?: (url: string) => void;
};

/**
 * Start the sign-in redirect for a re-check 401, unless one already started in this tab within
 * the last minute. Returns whether it redirected.
 */
export function redirectForRecheck(deps: RecheckDeps = {}): boolean {
  const now = (deps.now ?? Date.now)();
  const navigate = deps.navigate ?? assign;
  if (redirecting) return true;
  try {
    const storage = (deps.storage ?? (() => window.sessionStorage))();
    const last = Number(storage.getItem(STORAGE_KEY));
    if (
      Number.isFinite(last) &&
      last > 0 &&
      now - last >= 0 &&
      now - last < RECHECK_MIN_INTERVAL_MS
    ) {
      refused = true;
      return false;
    }
    storage.setItem(STORAGE_KEY, String(now));
  } catch {
    refused = true;
    return false;
  }
  redirecting = true;
  navigate(signInUrl(window.location.pathname + window.location.search + window.location.hash));
  return true;
}

/**
 * `apiFetch` calls this for the re-check 401: redirect now, or hold while input is unsaved.
 * Returns whether it redirected.
 */
export function handleRecheck(method: string, deps: RecheckDeps = {}): boolean {
  if (redirecting || !hasUnsavedInput()) return redirectForRecheck(deps);
  if (WRITES.has(method.toUpperCase())) setHold("ended");
  else if (hold === "none") setHold("held");
  return false;
}

/** `apiFetch` calls this for every answered request: does it show the session is fresh again? */
export function noteAnswered(method: string): void {
  const write = WRITES.has(method.toUpperCase());
  if (!write) refused = false;
  if (hold === "none") return;
  if (hold === "ended" || !write) setHold("none");
}

export function recheckHold(): RecheckHold {
  return hold;
}

/** The hold, for the notice and for AuthGate (which keeps the page while it lasts). */
export function useRecheckHold(): RecheckHold {
  return useSyncExternalStore(
    (listener) => {
      holdListeners.add(listener);
      return () => holdListeners.delete(listener);
    },
    () => hold,
  );
}

/** Whether this page is already on its way to sign-in (AuthGate shows a note, not the screen). */
export function recheckRedirecting(): boolean {
  return redirecting;
}

/** Whether the last re-check 401 was left to the Sign in screen (the loop guard). */
export function recheckRefused(): boolean {
  return refused;
}

/** Tests only: forget a redirect in progress; `navigate` replaces `location.assign`. */
export function resetRecheckForTests(navigate?: (url: string) => void): void {
  redirecting = false;
  refused = false;
  hold = "none";
  assign = navigate ?? ((url: string) => window.location.assign(url));
}
