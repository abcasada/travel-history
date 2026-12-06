import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { BaseMap } from "../map/BaseMap";
import { MapLayers } from "../map/MapLayers";
import { ListRoutes } from "../pages/routes";
import { MOBILE_TABS, type MobileTab, mapSize, mobileTab } from "./mobileTabs";

/**
 * Mobile shell (ui.md §18.3, D-150): map above, the page below, tabs Map / Trips / History / Me
 * at the bottom. Browse and light editing only; the route editor, review queue and stats are
 * desktop chunks this shell never imports. The account menu is the Me tab.
 *
 * Safe areas: `viewport-fit=cover` (index.html) lets an installed iOS app reach the screen's
 * edges, so the header, the sides and the tab bar pad themselves by the insets.
 */
export function MobileShell() {
  const location = useLocation();
  const navigate = useNavigate();
  const current = mobileTab(location.pathname);
  // Each tab comes back to where it was left (with its filters), as phone apps' tabs do;
  // tapping the open tab goes to its first page.
  const lastVisited = useRef<Partial<Record<MobileTab, string>>>({});
  useEffect(() => {
    if (current) lastVisited.current[current] = location.pathname + location.search;
  }, [current, location.pathname, location.search]);

  const size = mapSize(location.pathname);
  const [flipped, setFlipped] = useState<string | null>(null);
  // The larger-map/larger-list choice holds on the page it was made on; a new page starts at
  // its own split.
  const bigMap = (size === "large") !== (flipped === location.pathname);

  return (
    <div className="touch-ui flex h-full flex-col pr-[env(safe-area-inset-right)] pl-[env(safe-area-inset-left)]">
      <header className="flex items-center border-b bg-white px-3 pt-[env(safe-area-inset-top)]">
        <span className="py-2 font-semibold text-blue-800">◉ Travel</span>
      </header>
      <div
        data-testid="mobile-map"
        data-size={size === "none" ? "none" : bigMap ? "large" : "small"}
        className={size === "none" ? "hidden" : bigMap ? "h-[62%] shrink-0" : "h-[34%] shrink-0"}
      >
        <BaseMap>
          <MapLayers />
        </BaseMap>
      </div>
      {size !== "none" && (
        <button
          type="button"
          className="flex h-9 shrink-0 items-center justify-center gap-2 border-y bg-slate-50 text-xs text-slate-600"
          onClick={() => setFlipped((f) => (f === location.pathname ? null : location.pathname))}
        >
          <span aria-hidden="true" className="h-1 w-10 rounded-full bg-slate-300" />
          {bigMap ? "Larger list" : "Larger map"}
        </button>
      )}
      <main className="min-h-0 flex-1 overflow-auto bg-white">
        <ListRoutes />
      </main>
      <nav
        aria-label="Tabs"
        className="grid grid-cols-4 border-t bg-white pb-[env(safe-area-inset-bottom)] text-center text-sm"
      >
        {MOBILE_TABS.map(({ tab, to, label }) => (
          <Link
            key={tab}
            to={to}
            aria-current={current === tab ? "page" : undefined}
            className={`flex min-h-14 items-center justify-center ${current === tab ? "font-semibold text-blue-800" : "text-slate-700"}`}
            onClick={(event) => {
              const back = lastVisited.current[tab];
              if (current !== tab && back && back !== to) {
                event.preventDefault();
                navigate(back);
              }
            }}
          >
            {label}
          </Link>
        ))}
      </nav>
    </div>
  );
}
