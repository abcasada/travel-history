import { reauthUrl } from "./reauth";

/** Shown instead of a decision's buttons until the Admin has signed in again (auth.md §7.3). */
export function ReauthNotice({ action }: { action: string }) {
  return (
    <div className="rounded border border-amber-300 bg-amber-50 p-3 text-sm" role="note">
      <p className="mb-2">
        To {action}, confirm it's you: sign in again. You come back here, and the buttons work for
        five minutes.
      </p>
      <a className="rounded-md bg-blue-700 px-3 py-1.5 font-medium text-white" href={reauthUrl()}>
        Sign in again
      </a>
    </div>
  );
}
