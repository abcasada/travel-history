/**
 * Notifications adapter (auth.md §7.5, §19.2; item 37): Web Push through the app's service
 * worker. The browser's permission is asked only from a click ("Turn on"), never on load.
 *
 * The desktop app (D-470) has no Web Push (an embedded webview has no push service to wake
 * it); it shows native notifications for what happens on that computer instead: a new Timeline
 * export in the watched folder (from the wrapper itself) and `notifyHere` from the page.
 *
 * A browser's subscription belongs to one account on the server (accounts 0008). This device
 * remembers which account subscribed it (`ACCOUNT_KEY`), so a second person signing in on a
 * shared browser sees notifications as off here and gets none of the first person's until
 * they turn them on themselves (which moves the subscription to them).
 */
import { desktopInvoke, isDesktop } from "./desktop";
import { isIos, isStandalone } from "./install";

export type PushSupport = "supported" | "ios-install" | "desktop" | "unsupported";

const ACCOUNT_KEY = "travel.push.account";

export function notificationsSupported(): boolean {
  return "Notification" in window && "serviceWorker" in navigator && "PushManager" in window;
}

/** iOS has Web Push only in a home-screen app (16.4+); Safari tabs have no PushManager. */
export function pushSupport(): PushSupport {
  if (isDesktop()) return "desktop";
  if (notificationsSupported()) return "supported";
  if (isIos() && !isStandalone()) return "ios-install";
  return "unsupported";
}

export function permission(): NotificationPermission {
  return "Notification" in window ? Notification.permission : "denied";
}

async function registration(): Promise<ServiceWorkerRegistration | undefined> {
  if (!("serviceWorker" in navigator)) return undefined;
  // The dev server registers no worker (main.tsx); a build registers /app/sw.js.
  return navigator.serviceWorker.getRegistration("/app/");
}

export async function currentSubscription(): Promise<PushSubscription | null> {
  const reg = await registration();
  return reg ? reg.pushManager.getSubscription() : null;
}

/** base64url (the server's VAPID public key) to the bytes `subscribe` takes. */
export function keyBytes(base64url: string): Uint8Array<ArrayBuffer> {
  const padded = base64url.replace(/-/g, "+").replace(/_/g, "/");
  const binary = atob(padded + "=".repeat((4 - (padded.length % 4)) % 4));
  const bytes = new Uint8Array(new ArrayBuffer(binary.length));
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

function sameKey(subscription: PushSubscription, key: Uint8Array): boolean {
  const current = subscription.options.applicationServerKey;
  if (!current) return false;
  const bytes = new Uint8Array(current);
  return bytes.length === key.length && bytes.every((b, i) => b === key[i]);
}

export class PushError extends Error {
  constructor(readonly reason: "blocked" | "no-worker" | "failed") {
    super(reason);
  }
}

export interface BrowserSubscription {
  endpoint: string;
  keys: { p256dh: string; auth: string };
}

function toBody(subscription: PushSubscription): BrowserSubscription {
  const json = subscription.toJSON();
  return {
    endpoint: subscription.endpoint,
    keys: { p256dh: json.keys?.p256dh ?? "", auth: json.keys?.auth ?? "" },
  };
}

/** Ask for permission (call from a click) and subscribe this browser with the server's key. */
export async function subscribe(publicKey: string): Promise<BrowserSubscription> {
  const reg = await registration();
  if (!reg) throw new PushError("no-worker");
  const answer = await Notification.requestPermission();
  if (answer !== "granted") throw new PushError("blocked");
  const key = keyBytes(publicKey);
  let subscription = await reg.pushManager.getSubscription();
  // A subscription made with another server key (the key was replaced) can't be used.
  if (subscription && !sameKey(subscription, key)) {
    await subscription.unsubscribe();
    subscription = null;
  }
  try {
    subscription ??= await reg.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: key,
    });
  } catch {
    throw new PushError("failed");
  }
  return toBody(subscription);
}

/** Unsubscribe this browser; the endpoint to remove on the server, if there was one. */
export async function unsubscribe(): Promise<string | null> {
  const subscription = await currentSubscription();
  if (!subscription) return null;
  const endpoint = subscription.endpoint;
  await subscription.unsubscribe();
  return endpoint;
}

export function subscribedAccount(): number | null {
  try {
    const value = window.localStorage.getItem(ACCOUNT_KEY);
    return value ? Number(value) : null;
  } catch {
    return null;
  }
}

export function rememberAccount(accountId: number | null) {
  try {
    if (accountId === null) window.localStorage.removeItem(ACCOUNT_KEY);
    else window.localStorage.setItem(ACCOUNT_KEY, String(accountId));
  } catch {
    // Private mode: the control just shows "off" next time.
  }
}

/** This browser's subscription if this account made it (else null). */
export async function ownSubscription(accountId: number): Promise<BrowserSubscription | null> {
  if (!notificationsSupported() || permission() !== "granted") return null;
  if (subscribedAccount() !== accountId) return null;
  const subscription = await currentSubscription();
  return subscription ? toBody(subscription) : null;
}

/**
 * A notification about something this device just did (an import finished while the page was
 * in the background). Native in the desktop app; in a browser only where this site may
 * already notify (never asks), through the service worker.
 */
export async function notifyHere(title: string, body: string): Promise<void> {
  if (isDesktop()) {
    await desktopInvoke<void>("notify", { title, body }).catch(() => undefined);
    return;
  }
  if (!notificationsSupported() || permission() !== "granted") return;
  const reg = await registration();
  await reg?.showNotification(title, { body }).catch(() => undefined);
}
