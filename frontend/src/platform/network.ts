/**
 * Network status (offline shell, D-130). `navigator.onLine` is false only when the device has
 * no network at all; a server that can't be reached still counts as online, and the screens
 * say "Couldn't reach the server" for that.
 */
import { useSyncExternalStore } from "react";

function subscribe(listener: () => void) {
  window.addEventListener("online", listener);
  window.addEventListener("offline", listener);
  return () => {
    window.removeEventListener("online", listener);
    window.removeEventListener("offline", listener);
  };
}

export function useOnline(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => navigator.onLine,
    () => true,
  );
}
