import { signInUrl } from "../api/client";
import { type RecheckHold, useRecheckHold } from "../auth/recheck";
import { useOnline } from "../platform/network";
import { applyUpdate, useUpdateState } from "../platform/updates";

/** App-wide notices above every screen: no network, a new version waiting (D-130), and a
 * re-check held for unsaved input (D-131). */
export function AppStatus() {
  const online = useOnline();
  const update = useUpdateState();
  const hold = useRecheckHold();
  if (online && update === "none" && hold === "none") return null;
  return (
    <div className="pointer-events-none fixed inset-x-0 bottom-[calc(4rem+env(safe-area-inset-bottom))] z-50 flex flex-col items-center gap-2 px-4">
      {hold !== "none" && <RecheckNotice hold={hold} />}
      {!online && (
        <p
          role="status"
          className="pointer-events-auto rounded-md bg-slate-800 px-3 py-2 text-sm text-white shadow-lg"
        >
          Offline. Saving needs a connection.
        </p>
      )}
      {update === "ready" && (
        <div
          role="status"
          className="pointer-events-auto flex items-center gap-3 rounded-md bg-blue-700 px-3 py-2 text-sm text-white shadow-lg"
        >
          <span>A new version of Travel History is ready.</span>
          <button
            type="button"
            className="rounded bg-white px-2 py-1 font-medium text-blue-700"
            onClick={applyUpdate}
          >
            Reload
          </button>
        </div>
      )}
    </div>
  );
}

/**
 * The hourly re-check waits for unsaved input (D-131). Held: the server still takes the save
 * (D-122), and the sign-in follows it. Ended: the save was refused; signing in again in another
 * tab renews the session for this one too (same cookie), so the input can be saved here after.
 */
function RecheckNotice({ hold }: { hold: Exclude<RecheckHold, "none"> }) {
  const ended = hold === "ended";
  return (
    <div
      role={ended ? "alert" : "status"}
      data-testid="recheck-notice"
      className={`pointer-events-auto max-w-xl rounded-md px-3 py-2 text-sm text-white shadow-lg ${ended ? "bg-red-800" : "bg-amber-800"}`}
    >
      <p>
        {ended
          ? "Your session has ended, so that change wasn't saved. What you typed is still here: sign in again in a new tab, then save again here."
          : "Your sign-in needs a fresh check. Save or discard your changes, and the app signs in again by itself."}
      </p>
      <a
        className="mt-1 inline-block font-medium underline"
        href={signInUrl("/app/")}
        target="_blank"
        rel="noopener"
      >
        Sign in again in a new tab
      </a>
    </div>
  );
}
