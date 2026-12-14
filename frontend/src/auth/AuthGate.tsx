import type { ReactNode } from "react";
import { createContext, useContext } from "react";
import { ApiError, isRecheckError, signInUrl } from "../api/client";
import { type MeOut, useGetMe } from "../api/generated";
import { useOnline } from "../platform/network";
import { PrivacyNotice } from "./PrivacyNotice";
import { recheckRedirecting, recheckRefused, useRecheckHold } from "./recheck";
import { Welcome } from "./Welcome";

const MeContext = createContext<MeOut | null>(null);

export function useMe(): MeOut {
  const me = useContext(MeContext);
  if (!me) throw new Error("useMe outside AuthGate");
  return me;
}

/** The signed-in account, or null where there is no AuthGate (the basemap works either way). */
export function useOptionalMe(): MeOut | null {
  return useContext(MeContext);
}

/** Renders children only for a signed-in user who has acknowledged the honesty notice and seen
 * the first-login welcome. */
export function AuthGate({ children }: { children: ReactNode }) {
  const me = useGetMe();
  const online = useOnline();
  // Re-render when a held re-check ends (the loop guard may then refuse the redirect).
  useRecheckHold();
  // Offline before the account loaded (the service worker's shell after an offline reload):
  // say so instead of "Loading…" forever. React Query fetches again when the network returns.
  if (!online && !me.data) return <Offline />;
  if (me.isPending) {
    return <Centered>Loading…</Centered>;
  }
  if (me.isError) {
    // A re-check held for unsaved input (D-131), or a session made fresh again since (sign-in in
    // another tab): keep the page, and the form, on screen. Only the loop guard's refusal shows
    // the Sign in screen here.
    if (
      me.data?.privacy_notice_ack_at &&
      isRecheckError(me.error) &&
      !recheckRedirecting() &&
      !recheckRefused()
    ) {
      return <MeContext value={me.data}>{children}</MeContext>;
    }
    if (me.error instanceof ApiError && me.error.status === 401) {
      // The hourly re-check already sent this page to sign-in (recheck.ts); don't offer a button.
      if (recheckRedirecting()) return <Centered>Signing in again…</Centered>;
      return <SignIn />;
    }
    return <Centered>Couldn't reach the server. Try again shortly.</Centered>;
  }
  if (!me.data.privacy_notice_ack_at) return <PrivacyNotice />;
  if (!me.data.onboarding_done_at) return <Welcome me={me.data} />;
  return <MeContext value={me.data}>{children}</MeContext>;
}

function Offline() {
  return (
    <Centered>
      <h1 className="mb-2 text-2xl font-semibold">You're offline</h1>
      <p className="max-w-sm text-slate-600">
        Travel History needs a connection to load your trips. It carries on by itself when you're
        back online.
      </p>
    </Centered>
  );
}

function SignIn() {
  return (
    <Centered>
      <h1 className="mb-2 text-2xl font-semibold">Travel History</h1>
      <p className="mb-6 text-slate-600">Sign in to see your family's trips.</p>
      <a className="rounded-md bg-blue-700 px-4 py-2 font-medium text-white" href={signInUrl()}>
        Sign in
      </a>
    </Centered>
  );
}

export function Centered({ children }: { children: ReactNode }) {
  return (
    <div className="flex h-full flex-col items-center justify-center p-6 text-center">
      {children}
    </div>
  );
}
