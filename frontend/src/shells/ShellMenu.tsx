import { Link } from "react-router";
import { csrfToken } from "../api/client";
import { useMe } from "../auth/AuthGate";
import { homePaths } from "../homes/paths";
import { importPaths } from "../imports/paths";
import { promptInstall, useInstallMethod } from "../platform/install";
import { transfersPath } from "../transfers/paths";
import { paths } from "../trips/paths";
import { DesktopEntry } from "./DesktopEntry";
import { PushEntry } from "./PushEntry";
import { type ShellOverride, useShellMode } from "./useShellMode";

const LABELS: Record<ShellOverride, string> = {
  auto: "Automatic layout",
  desktop: "Desktop layout",
  mobile: "Mobile layout",
};

/** The account pages, in menu order. Viewers can't create, so they get only the read-only
 * pages. Shared by the desktop menu and the mobile Me tab (D-150). */
export function accountLinks(role: string): { to: string; text: string }[] {
  const editor = role !== "viewer";
  return [
    ...(editor
      ? [
          { to: importPaths.list, text: "Import trips from a spreadsheet" },
          // Lists behind the trip pages (item 21b): tags, purposes, people.
          { to: paths.tags, text: "My tags" },
          { to: paths.purposes, text: "My purposes" },
          { to: paths.people, text: "People" },
          { to: paths.flights, text: "Flights" },
          // Home history (item 16): private, so an account page rather than a main tab.
          { to: homePaths.list, text: "Homes" },
        ]
      : []),
    // Offers of trips and vehicles, made and received (item 35); Viewers hand on frozen trips.
    { to: transfersPath, text: "Transfers" },
    { to: "/trackers", text: "Location trackers" },
    // The companion app's upload tokens (D-290); Viewers see the ones left from before.
    { to: "/devices", text: "Upload devices" },
    { to: "/about", text: "About and data sources" },
    // Requests to join, the allowlist, linking new accounts (item 36).
    ...(role === "admin" ? [{ to: "/admin", text: "Access requests" }] : []),
  ];
}

/** Closes the desktop menu (a `<details>`) after a pick; harmless on the Me page. */
function closeMenu(element: HTMLElement) {
  element.closest("details")?.removeAttribute("open");
}

/** Account menu (desktop shell): who is signed in, the account pages, the manual layout switch,
 * install, notifications on this device, and sign-out. The mobile shell shows the same entries on its Me tab. */
export function ShellMenu() {
  const me = useMe();
  return (
    <details className="relative">
      <summary className="cursor-pointer list-none rounded px-2 py-1 hover:bg-slate-100">
        {me.display_name || me.email}
      </summary>
      <div className="absolute right-0 z-20 mt-1 w-56 rounded-md border bg-white p-2 shadow-lg">
        <LayoutSelect />
        {accountLinks(me.role).map(({ to, text }) => (
          <Link
            key={to}
            to={to}
            className="mb-1 block rounded px-2 py-1 hover:bg-slate-100"
            onClick={(e) => closeMenu(e.currentTarget)}
          >
            {text}
          </Link>
        ))}
        <InstallEntry />
        <DesktopEntry />
        <PushEntry />
        <SignOut />
      </div>
    </details>
  );
}

/** The manual desktop/mobile switch, stored per device (ui.md §18.1). */
export function LayoutSelect() {
  const { override, setOverride } = useShellMode();
  return (
    <>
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
    </>
  );
}

export function SignOut() {
  return (
    <form method="post" action="/auth/logout">
      <input type="hidden" name="csrfmiddlewaretoken" value={csrfToken() ?? ""} />
      <button type="submit" className="w-full rounded px-2 py-1 text-left hover:bg-slate-100">
        Sign out
      </button>
    </form>
  );
}

/** Install where the platform offers it (D-130): Chromium's prompt, or iOS's Share menu. */
export function InstallEntry() {
  const method = useInstallMethod();
  if (method === "prompt") {
    return (
      <button
        type="button"
        className="mb-1 w-full rounded px-2 py-1 text-left hover:bg-slate-100"
        onClick={(e) => {
          closeMenu(e.currentTarget);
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
