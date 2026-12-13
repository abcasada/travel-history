import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import {
  getGetPushConfigQueryKey,
  sendTestPush,
  subscribePush,
  unsubscribePush,
  useGetPushConfig,
} from "../api/generated";
import { useMe } from "../auth/AuthGate";
import {
  ownSubscription,
  PushError,
  permission,
  pushSupport,
  rememberAccount,
  subscribe,
  unsubscribe,
} from "../platform/notifications";

type State = "checking" | "off" | "on" | "blocked" | "busy";

const ROW = "mb-1 w-full rounded px-2 py-1 text-left hover:bg-slate-100";

/**
 * "Notifications on this device" in the account menu and on the Me tab (auth.md §7.5, item
 * 37): per browser, off until the person turns it on here (the permission prompt follows that
 * click). Shown only where the server can send Web Push (a VAPID key) and the browser can
 * receive it; on an iPhone outside the home-screen app it says to install first.
 */
export function PushEntry() {
  const me = useMe();
  const config = useGetPushConfig();
  const queryClient = useQueryClient();
  const [state, setState] = useState<State>("checking");
  const [note, setNote] = useState("");
  const support = pushSupport();

  useEffect(() => {
    let live = true;
    if (support !== "supported") return;
    void ownSubscription(me.id).then((own) => {
      if (!live) return;
      setState(own ? "on" : permission() === "denied" ? "blocked" : "off");
    });
    return () => {
      live = false;
    };
  }, [me.id, support]);

  if (!config.data?.available || !config.data.public_key) return null;
  if (support === "ios-install") {
    return (
      <p className="mb-1 px-2 py-1 text-sm text-slate-600">
        For notifications on this iPhone or iPad, install the app first (Share, then Add to Home
        Screen) and turn them on there.
      </p>
    );
  }
  if (support !== "supported" || state === "checking") return null;
  const publicKey = config.data.public_key;
  const refresh = () => queryClient.invalidateQueries({ queryKey: getGetPushConfigQueryKey() });

  const turnOn = async () => {
    setState("busy");
    setNote("");
    try {
      await subscribePush(await subscribe(publicKey));
      rememberAccount(me.id);
      setState("on");
    } catch (error) {
      if (error instanceof PushError && error.reason === "blocked") {
        setState(permission() === "denied" ? "blocked" : "off");
      } else {
        setState("off");
        setNote("Couldn't turn notifications on. Try again later.");
      }
    }
    void refresh();
  };

  const turnOff = async () => {
    setState("busy");
    setNote("");
    try {
      const endpoint = await unsubscribe();
      if (endpoint) await unsubscribePush({ endpoint });
    } catch {
      // The browser's subscription is gone either way; the server drops a dead one on its own.
    }
    rememberAccount(null);
    setState("off");
    void refresh();
  };

  const test = async () => {
    setNote("");
    try {
      await sendTestPush();
      setNote("Sent. It should arrive in a few seconds.");
    } catch {
      setNote("Couldn't send a test just now.");
    }
  };

  return (
    <div className="mb-1" data-testid="push-entry">
      {state === "blocked" ? (
        <p className="px-2 py-1 text-sm text-slate-600">
          Notifications are blocked for this site in the browser's settings.
        </p>
      ) : state === "on" ? (
        <>
          <p className="px-2 py-1 text-sm text-slate-600">Notifications are on for this device.</p>
          <button type="button" className={ROW} onClick={() => void test()}>
            Send a test notification
          </button>
          <button type="button" className={ROW} onClick={() => void turnOff()}>
            Turn off notifications
          </button>
        </>
      ) : (
        <button
          type="button"
          className={ROW}
          disabled={state === "busy"}
          onClick={() => void turnOn()}
        >
          Turn on notifications on this device
        </button>
      )}
      {note && (
        <p role="status" className="px-2 text-xs text-slate-600">
          {note}
        </p>
      )}
    </div>
  );
}

/**
 * Keeps this browser's subscription current on the server once per sign-in (a browser may
 * rotate its endpoint; the server drops the old one when its push service says it's gone).
 * Only a subscription this account made on this device (platform/notifications.ts).
 */
export function PushSync() {
  const me = useMe();
  useEffect(() => {
    void ownSubscription(me.id)
      .then((own) => (own ? subscribePush(own) : undefined))
      .catch(() => undefined);
  }, [me.id]);
  return null;
}
