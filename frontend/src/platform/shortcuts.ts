/**
 * Keyboard shortcuts adapter (PLAN.md §18.4, §19.2). Bindings are single keys ("?", "/", "[")
 * or two-key sequences ("g m"). No Ctrl/Alt/Meta combinations are ever bound, so browser and OS
 * shortcuts keep working. Keys typed into form fields are ignored, except Escape. The same
 * in-page handling runs in the desktop app (D-470), which adds one system-wide shortcut that
 * brings its window to the front: off by default, keys fixed by the app (a page can't choose
 * keys to listen for outside its window).
 */
import { useEffect, useRef } from "react";
import { type DesktopInfo, desktopInvoke, isDesktop } from "./desktop";

export type ShortcutHandler = (event: KeyboardEvent) => void;
export type ShortcutMap = Record<string, ShortcutHandler>;

const SEQUENCE_TIMEOUT_MS = 1000;
const NOT_TYPED = new Set(["checkbox", "radio", "button", "submit", "reset"]);

export function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  // A ticked checkbox keeps focus, and j/k/x must keep working after clicking one.
  if (tag === "INPUT") return !NOT_TYPED.has((target as HTMLInputElement).type);
  return tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable === true;
}

/** Enter on a focused link or button activates it; a bound Enter must not steal that. */
function activatesOnEnter(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && target.closest("a[href], button, summary") !== null;
}

/** Every map bound on one target shares one listener, so a sequence started for one map ("g"
 * then "r" in the shell) is never also read as a single key by another ("r" rejects in the
 * review queue). Maps fire in the order they were bound. */
type Registry = { maps: ShortcutMap[]; pending: string | null; pendingAt: number };
const registries = new WeakMap<Window | HTMLElement, Registry>();

function handlersFor(maps: ShortcutMap[], binding: string): ShortcutHandler[] {
  return maps.flatMap((map) => (map[binding] ? [map[binding]] : []));
}

export function bindShortcuts(map: ShortcutMap, target: Window | HTMLElement = window) {
  let registry = registries.get(target);
  if (!registry) {
    const created: Registry = { maps: [], pending: null, pendingAt: 0 };
    registry = created;
    registries.set(target, created);
    target.addEventListener("keydown", (event) => onKeyDown(created, event));
  }
  const own = registry;
  // A copy, so binding the same object twice still unbinds one at a time.
  const entry = { ...map };
  own.maps.push(entry);
  return () => {
    own.maps = own.maps.filter((m) => m !== entry);
  };
}

function onKeyDown(registry: Registry, event: Event) {
  const e = event as KeyboardEvent;
  if (!registry.maps.length) return;
  if (e.ctrlKey || e.metaKey || e.altKey || e.repeat) return;
  // Pressing Shift on its way to "*" or "J" must not cancel a pending sequence.
  if (e.key === "Shift") return;
  if (isTypingTarget(e.target) && e.key !== "Escape") return;
  if (e.key === "Enter" && activatesOnEnter(e.target)) return;
  const maps = [...registry.maps];
  const now = Date.now();
  if (registry.pending && now - registry.pendingAt <= SEQUENCE_TIMEOUT_MS) {
    const handlers = handlersFor(maps, `${registry.pending} ${e.key}`);
    registry.pending = null;
    if (handlers.length) {
      e.preventDefault();
      for (const handler of handlers) handler(e);
      return;
    }
  }
  registry.pending = null;
  const handlers = handlersFor(maps, e.key);
  if (handlers.length) {
    e.preventDefault();
    for (const handler of handlers) handler(e);
    return;
  }
  if (maps.some((m) => Object.keys(m).some((binding) => binding.startsWith(`${e.key} `)))) {
    registry.pending = e.key;
    registry.pendingAt = now;
  }
}

/** React hook form; the latest handlers are always used without re-binding. */
export function useShortcuts(map: ShortcutMap, enabled = true) {
  const latest = useRef(map);
  latest.current = map;
  useEffect(() => {
    if (!enabled) return;
    const proxy: ShortcutMap = {};
    for (const key of Object.keys(latest.current)) {
      proxy[key] = (event) => latest.current[key]?.(event);
    }
    return bindShortcuts(proxy);
  }, [enabled]);
}

/** The desktop app's "show Travel" shortcut exists only there. */
export function globalShortcutAvailable(): boolean {
  return isDesktop();
}

/** Turns it on or off; `globalShortcut` false afterwards means another program has the keys. */
export function setGlobalShortcut(enabled: boolean): Promise<DesktopInfo> {
  return desktopInvoke<DesktopInfo>("set_global_shortcut", { enabled });
}
