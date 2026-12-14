/**
 * Install adapter (PLAN.md §19.2, D-19). The PWA installs through the browser: Chromium
 * (Android, Windows, Linux) fires `beforeinstallprompt`, which we hold until the menu's
 * "Install app" asks for it; iOS has no prompt, only Share → Add to Home Screen, so the menu
 * explains that instead. The desktop app (D-470) is installed by definition: no entry.
 */
import { useSyncExternalStore } from "react";
import { isDesktop } from "./desktop";

export type InstallMethod = "prompt" | "ios" | "installed" | "unsupported";

/** Chromium's event; not in the DOM typings. */
interface BeforeInstallPromptEvent extends Event {
  prompt(): Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

let deferred: BeforeInstallPromptEvent | null = null;
let installedHere = false;
const listeners = new Set<() => void>();

function emit() {
  for (const listener of listeners) listener();
}

/** Call once at startup, before React renders: the event can fire before any component mounts. */
export function listenForInstallPrompt(win: Window = window): () => void {
  const onPrompt = (event: Event) => {
    // Keep Chrome's mini-infobar away; the menu entry shows the prompt when asked.
    event.preventDefault();
    deferred = event as BeforeInstallPromptEvent;
    emit();
  };
  const onInstalled = () => {
    deferred = null;
    installedHere = true;
    emit();
  };
  win.addEventListener("beforeinstallprompt", onPrompt);
  win.addEventListener("appinstalled", onInstalled);
  return () => {
    win.removeEventListener("beforeinstallprompt", onPrompt);
    win.removeEventListener("appinstalled", onInstalled);
  };
}

export function isStandalone(): boolean {
  const iosStandalone = (navigator as Navigator & { standalone?: boolean }).standalone === true;
  return iosStandalone || window.matchMedia?.("(display-mode: standalone)").matches === true;
}

export function isIos(nav: Navigator = navigator): boolean {
  // iPadOS reports itself as a Mac; touch points give it away.
  return (
    /iPad|iPhone|iPod/.test(nav.userAgent) ||
    (nav.platform === "MacIntel" && nav.maxTouchPoints > 1)
  );
}

export function installMethod(): InstallMethod {
  if (installedHere || isDesktop() || isStandalone()) return "installed";
  if (deferred) return "prompt";
  if (isIos()) return "ios";
  return "unsupported";
}

/** Shows the browser's install dialog. True when the person accepted. */
export async function promptInstall(): Promise<boolean> {
  const event = deferred;
  if (!event) return false;
  // A prompt event works once; Chrome fires a fresh one if the person dismisses it.
  deferred = null;
  emit();
  await event.prompt();
  const { outcome } = await event.userChoice;
  return outcome === "accepted";
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  const media = window.matchMedia?.("(display-mode: standalone)");
  media?.addEventListener?.("change", listener);
  return () => {
    listeners.delete(listener);
    media?.removeEventListener?.("change", listener);
  };
}

export function useInstallMethod(): InstallMethod {
  return useSyncExternalStore(subscribe, installMethod, () => "unsupported");
}

export function resetInstallForTests() {
  deferred = null;
  installedHere = false;
}
