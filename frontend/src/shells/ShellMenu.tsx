import { Link } from "react-router";
import { csrfToken } from "../api/client";
import { useMe } from "../auth/AuthGate";
import { promptInstall, useInstallMethod } from "../platform/install";
import { paths } from "../trips/paths";
import { type ShellOverride, useShellMode } from "./useShellMode";

const LABELS: Record<ShellOverride, string> = {
  auto: "Automatic layout",
  desktop: "Desktop layout",
  mobile: "Mobile layout",
};

/** Account menu: who is signed in, the manual layout switch, and sign-out. */
export function ShellMenu() {
  const me = useMe();
  const { override, setOverride } = useShellMode();
  return (
    <details className="relative">
      <summary className="cursor-pointer list-none rounded px-2 py-1 hover:bg-slate-100">
        {me.display_name || me.email}
      </summary>
      <div className="absolute right-0 z-20 mt-1 w-56 rounded-md border bg-white p-2 shadow-lg">
        <label className="block text-sm text-slate-600" htmlFor="shell-override">
          Layout
        </label>
        <select
          id="shell-override"
          className="mb-2 w-full rounded border px-2 py-1"
          value={override}
          onChange={(e) => setOverride(e.target.value as ShellOverride)}
        >
          {(Object.keys(LABELS) as ShellOverride[]).map((key) => (
            <option key={key} value={key}>
              {LABELS[key]}
            </option>
          ))}
        </select>
        {me.role !== "viewer" && (
          <Link
            to="/imports"
            className="mb-1 block rounded px-2 py-1 hover:bg-slate-100"
            onClick={(e) => e.currentTarget.closest("details")?.removeAttribute("open")}
          >
            Import trips from a spreadsheet
          </Link>
        )}
        {me.role !== "viewer" && (
          <>
            {/* Lists behind the trip pages (item 21b): tags, purposes, people. */}
            {(
              [
                [paths.tags, "My tags"],
                [paths.purposes, "My purposes"],
                [paths.people, "People"],
                [paths.flights, "Flights"],
              ] as const
            ).map(([to, text]) => (
              <Link
                key={to}
                to={to}
                className="mb-1 block rounded px-2 py-1 hover:bg-slate-100"
                onClick={(e) => e.currentTarget.closest("details")?.removeAttribute("open")}
              >
                {text}
              </Link>
            ))}
          </>
        )}
        <Link
          to="/trackers"
          className="mb-1 block rounded px-2 py-1 hover:bg-slate-100"
          onClick={(e) => e.currentTarget.closest("details")?.removeAttribute("open")}
        >
          Location trackers
        </Link>
        <Link
          to="/about"
          className="mb-1 block rounded px-2 py-1 hover:bg-slate-100"
          onClick={(e) => e.currentTarget.closest("details")?.removeAttribute("open")}
        >
          About and data sources
        </Link>
        <InstallEntry />
        <form method="post" action="/auth/logout">
          <input type="hidden" name="csrfmiddlewaretoken" value={csrfToken() ?? ""} />
          <button type="submit" className="w-full rounded px-2 py-1 text-left hover:bg-slate-100">
            Sign out
          </button>
        </form>
      </div>
    </details>
  );
}

/** Install where the platform offers it (D-130): Chromium's prompt, or iOS's Share menu. */
function InstallEntry() {
  const method = useInstallMethod();
  if (method === "prompt") {
    return (
      <button
        type="button"
        className="mb-1 w-full rounded px-2 py-1 text-left hover:bg-slate-100"
        onClick={(e) => {
          e.currentTarget.closest("details")?.removeAttribute("open");
          void promptInstall();
        }}
      >
        Install app
      </button>
    );
  }
  if (method === "ios") {
    return (
      <p className="mb-1 px-2 py-1 text-sm text-slate-600">
        To install, tap Share, then Add to Home Screen.
      </p>
    );
  }
  return null;
}
