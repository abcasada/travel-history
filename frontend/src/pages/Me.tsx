import { Link } from "react-router";
import { useMe } from "../auth/AuthGate";
import { DesktopEntry } from "../shells/DesktopEntry";
import { PushEntry } from "../shells/PushEntry";
import { accountLinks, InstallEntry, LayoutSelect, SignOut } from "../shells/ShellMenu";
import { statsPath } from "../stats/filter";

/** The mobile shell's Me tab (D-150): the desktop account menu as a page, with rows big enough
 * to tap. The desktop shell can open it too, but links to it from nowhere. */
export function MePage() {
  const me = useMe();
  return (
    <div className="p-4">
      <h2 className="text-lg font-semibold">{me.display_name || me.email}</h2>
      <nav aria-label="Account pages" className="mt-3">
        <ul className="divide-y rounded border">
          {/* The desktop shell has Stats in its top bar; on a phone it lives here (D-180). */}
          {[{ to: statsPath, text: "Statistics" }, ...accountLinks(me.role)].map(({ to, text }) => (
            <li key={to}>
              <Link to={to} className="flex min-h-12 items-center px-3 active:bg-slate-100">
                {text}
              </Link>
            </li>
          ))}
        </ul>
      </nav>
      <section aria-label="This device" className="mt-5">
        <h3 className="mb-2 font-medium">This device</h3>
        <LayoutSelect />
        <InstallEntry />
        <DesktopEntry />
        <PushEntry />
      </section>
      <div className="mt-5 rounded border">
        <SignOut />
      </div>
    </div>
  );
}
