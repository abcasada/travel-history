import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import {
  getGetMeQueryKey,
  type MeOut,
  useFinishOnboarding,
  useListTransfers,
} from "../api/generated";
import { IncomingOffers } from "../transfers/TransfersPage";
import { Centered } from "./AuthGate";

/** The first-login welcome (auth.md §7.3), once, after the honesty notice: whether the account
 * is linked to the person already on trips, and where to start. Accounts from before item 36
 * skip it (accounts migration 0007). */
export function Welcome({ me }: { me: MeOut }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const finish = useFinishOnboarding();
  const done = (to?: string) =>
    finish.mutate(undefined, {
      onSuccess: (updated) => {
        queryClient.setQueryData(getGetMeQueryKey(), updated);
        if (to) void navigate(to);
      },
    });
  const editor = me.role !== "viewer";
  // Trips or vehicles someone offered this account before its first sign-in (auth.md §7.3).
  const transfers = useListTransfers();
  const waiting = (transfers.data?.incoming ?? []).filter((o) => o.status === "pending");
  return (
    <Centered>
      <div className="max-w-lg space-y-4 text-left">
        <h1 className="text-2xl font-semibold">Welcome, {me.display_name || me.email}</h1>
        <section aria-label="Your person">
          {me.person_name ? (
            <p>
              Your account is linked to <strong>{me.person_name}</strong>, so you see the trips
              you're on.
            </p>
          ) : (
            <p>
              Your account isn't linked to a person yet. If Adam already put you on trips, he links
              your account to you and you'll see them; otherwise you add yourself the first time you
              add a trip.
            </p>
          )}
        </section>
        {editor ? (
          <section aria-label="Getting started" className="space-y-2">
            <p>Two ways to fill in where you've been:</p>
            <ul className="space-y-2">
              <li>
                <button
                  type="button"
                  className="text-left text-blue-800 underline disabled:opacity-50"
                  disabled={finish.isPending}
                  onClick={() => done("/history")}
                >
                  Import your Google Timeline
                </button>
                <span className="block text-sm text-slate-600">
                  Export it from Google Maps on your phone (Android or iPhone); the page says how.
                </span>
              </li>
              <li>
                <button
                  type="button"
                  className="text-left text-blue-800 underline disabled:opacity-50"
                  disabled={finish.isPending}
                  onClick={() => done("/trackers")}
                >
                  Set up live location tracking
                </button>
                <span className="block text-sm text-slate-600">
                  A tracker app on your phone sends your location here; scan the QR code it shows.
                </span>
              </li>
            </ul>
            <p className="text-sm text-slate-600">
              Both stay in the menu: History, and Location trackers.
            </p>
          </section>
        ) : (
          <p>You can look at the trips shared with you; Viewers don't add their own.</p>
        )}
        {waiting.length > 0 && transfers.data && (
          <section aria-label="Offered to you" className="space-y-2">
            <p>Someone offered you trips or vehicles they recorded for you:</p>
            <IncomingOffers offers={waiting} canReceive={transfers.data.can_receive} />
          </section>
        )}
        {finish.isError && <p className="text-sm text-red-700">Couldn't save. Try again.</p>}
        <button
          type="button"
          className="rounded-md bg-blue-700 px-4 py-2 font-medium text-white disabled:opacity-50"
          disabled={finish.isPending}
          onClick={() => done()}
        >
          Start
        </button>
      </div>
    </Centered>
  );
}
