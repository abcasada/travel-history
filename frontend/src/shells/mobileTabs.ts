/** The mobile shell's tabs (ui.md §18.3, D-150) and how much of the screen the map gets on each
 * page. Pure, so the routing rules are unit-tested without rendering the shell. */
import { homePaths, underHomes } from "../homes/paths";
import { selectedImportId } from "../imports/paths";
import { reviewPath } from "../review/paths";
import { statsPath } from "../stats/filter";
import { paths } from "../trips/paths";

export type MobileTab = "map" | "trips" | "history" | "me";

export const MOBILE_TABS: readonly { tab: MobileTab; to: string; label: string }[] = [
  { tab: "map", to: "/", label: "Map" },
  { tab: "trips", to: paths.list, label: "Trips" },
  // Item 12's bake-off page (/history/bakeoff), any later history page and the review queue
  // (item 19, linked from the History page) sit under this tab.
  { tab: "history", to: "/history", label: "History" },
  { tab: "me", to: paths.me, label: "Me" },
];

/** Account pages, reached from the Me tab (the desktop shell's account menu), and the
 * statistics page (item 28, D-180), which Me lists first. */
const ME_PAGES = [
  paths.me,
  statsPath,
  paths.tags,
  paths.purposes,
  paths.people,
  paths.flights,
  homePaths.list,
  "/imports",
  "/trackers",
  "/about",
];

function under(pathname: string, root: string): boolean {
  return pathname === root || pathname.startsWith(`${root}/`);
}

/** The tab a page belongs to; null for desktop-only pages (vehicles) and unknown paths, which
 * highlight no tab. */
export function mobileTab(pathname: string): MobileTab | null {
  if (pathname === "/") return "map";
  if (under(pathname, paths.list)) return "trips";
  if (under(pathname, "/history") || under(pathname, reviewPath)) return "history";
  if (ME_PAGES.some((root) => under(pathname, root))) return "me";
  return null;
}

/** "large" on the map home, "none" on pages that draw nothing on the map (account pages, the
 * flights list) and on the review queue, a plain list on a phone (its map preview is the
 * desktop's), "half" elsewhere. The map stays mounted when hidden (MapLibre is costly). */
export type MapSize = "large" | "half" | "none";

export function mapSize(pathname: string): MapSize {
  if (pathname === "/") return "large";
  if (under(pathname, paths.list) || under(pathname, "/history")) return "half";
  if (selectedImportId(pathname) !== null || pathname === statsPath) return "half";
  // Homes draw their pins, and the editor needs the map to place and drag one.
  if (underHomes(pathname)) return "half";
  return "none";
}
