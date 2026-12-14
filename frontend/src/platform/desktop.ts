/**
 * The desktop wrapper's bridge (android-desktop.md §19.2, D-470). Inside the Tauri app
 * (desktop/) the page can call a few native commands; everywhere else none of this exists and
 * every adapter keeps its PWA behaviour. Only modules in src/platform/ import this file.
 *
 * The wrapper grants its commands to the configured server's origin only and checks the
 * calling page again in each one (threat-model.md "Desktop wrapper").
 */

interface TauriInternals {
  invoke(cmd: string, args?: Record<string, unknown>): Promise<unknown>;
}

function internals(win: Window = window): TauriInternals | null {
  const value = (win as Window & { __TAURI_INTERNALS__?: Partial<TauriInternals> })
    .__TAURI_INTERNALS__;
  return value && typeof value.invoke === "function" ? (value as TauriInternals) : null;
}

/** True inside the desktop app. */
export function isDesktop(): boolean {
  return internals() !== null;
}

export class DesktopError extends Error {}

/** Calls a wrapper command; the wrapper's refusals become a DesktopError with its sentence. */
export async function desktopInvoke<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  const bridge = internals();
  if (!bridge) throw new DesktopError("Not in the desktop app.");
  try {
    return (await bridge.invoke(cmd, args)) as T;
  } catch (error) {
    throw new DesktopError(typeof error === "string" ? error : "The desktop app refused that.");
  }
}

export interface DesktopInfo {
  version: string;
  /** The watched folder's own name (not its path), or null when not watching. */
  watchFolder: string | null;
  globalShortcut: boolean;
  globalShortcutKeys: string;
}

export function desktopInfo(): Promise<DesktopInfo> {
  return desktopInvoke<DesktopInfo>("desktop_info");
}
