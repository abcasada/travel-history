/** The mobile shell's tabs (D-150): Map / Trips / History / Me, each tab remembering its page,
 * the account menu as the Me page, and the map's share of the screen. */
import { QueryClient } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";
import { listenForInstallPrompt } from "../platform/install";
import { ME, stubFetch } from "../test/fetch";
import { preloadDesktopShell } from "../test/lazy";
import { setDesktopMedia } from "../test/media";
import { EMPTY_MAP, makeDetail, makeTrip } from "../test/trips";

// Some tests switch to (or start on) the lazily loaded desktop shell.
preloadDesktopShell();

const LIST = { path: "/api/v1/trips", body: { count: 1, items: [makeTrip()] } };

function renderMobile(path: string, me = ME) {
  setDesktopMedia(false);
  stubFetch([
    { path: "/api/v1/me", body: me },
    { path: "/api/v1/trips/map", body: EMPTY_MAP },
    { path: "/api/v1/trips/10", body: makeDetail() },
    { path: "/api/v1/trips/10/tags", body: [] },
    { path: "/api/v1/trips/10/notes", body: [] },
    LIST,
  ]);
  window.history.pushState({}, "", `/app${path}`);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<App queryClient={client} />);
}

const here = () => window.location.pathname + window.location.search;

async function tabs() {
  return within(await screen.findByRole("navigation", { name: "Tabs" }));
}

test("four tabs, and the open page's tab is marked", async () => {
  renderMobile("/trips/10");
  const bar = await tabs();
  expect(bar.getAllByRole("link").map((l) => l.textContent)).toEqual([
    "Map",
    "Trips",
    "History",
    "Me",
  ]);
  expect(bar.getByRole("link", { name: "Trips" })).toHaveAttribute("aria-current", "page");
  expect(bar.getByRole("link", { name: "Map" })).not.toHaveAttribute("aria-current");
  // No desktop-only destinations and no header menu: the account lives on the Me tab.
  expect(screen.queryByRole("link", { name: "Review" })).toBeNull();
  expect(document.querySelector("summary")).toBeNull();
});

test("account pages belong to the Me tab", async () => {
  renderMobile("/tags");
  const bar = await tabs();
  expect(bar.getByRole("link", { name: "Me" })).toHaveAttribute("aria-current", "page");
});

test("a tab comes back to the page and filters it was left on; tapping it again goes to its start", async () => {
  const user = userEvent.setup();
  renderMobile("/trips?mode=drive");
  const bar = await tabs();
  await user.click(bar.getByRole("link", { name: "Me" }));
  expect(here()).toBe("/app/me");
  await user.click(bar.getByRole("link", { name: "Trips" }));
  expect(here()).toBe("/app/trips?mode=drive");
  await user.click(await screen.findByRole("link", { name: /Synthetic lake weekend/ }));
  expect(here()).toBe("/app/trips/10");
  await user.click(bar.getByRole("link", { name: "Map" }));
  expect(here()).toBe("/app");
  await user.click(bar.getByRole("link", { name: "Trips" }));
  expect(here()).toBe("/app/trips/10");
  await user.click(bar.getByRole("link", { name: "Trips" }));
  expect(here()).toBe("/app/trips");
});

test("the Me page holds the account menu: pages, layout, install and sign-out", async () => {
  const user = userEvent.setup();
  const stop = listenForInstallPrompt();
  renderMobile("/me");
  const account = await screen.findByRole("navigation", { name: "Account pages" });
  expect(
    within(account)
      .getAllByRole("link")
      .map((l) => l.textContent),
  ).toEqual([
    "Statistics",
    "Import trips from a spreadsheet",
    "My tags",
    "My purposes",
    "People",
    "Flights",
    "Homes",
    "Transfers",
    "Location trackers",
    "Upload devices",
    "About and data sources",
  ]);
  expect(screen.getByRole("heading", { name: ME.display_name })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Sign out" })).toBeInTheDocument();
  // 32a's install entry stays reachable on a phone.
  const prompted = vi.fn(async () => {});
  act(() => {
    const event = new Event("beforeinstallprompt", { cancelable: true });
    Object.assign(event, {
      prompt: prompted,
      userChoice: Promise.resolve({ outcome: "dismissed" }),
    });
    window.dispatchEvent(event);
  });
  await user.click(await screen.findByRole("button", { name: "Install app" }));
  expect(prompted).toHaveBeenCalled();
  // The layout switch: picking the desktop layout leaves the mobile shell.
  await user.selectOptions(screen.getByLabelText("Layout"), "desktop");
  expect(await screen.findByRole("link", { name: "Review" })).toBeInTheDocument();
  window.localStorage.removeItem("shell_override");
  stop();
});

test("viewers' Me page lists only the read-only pages", async () => {
  renderMobile("/me", { ...ME, role: "viewer" });
  const account = await screen.findByRole("navigation", { name: "Account pages" });
  expect(
    within(account)
      .getAllByRole("link")
      .map((l) => l.textContent),
  ).toEqual([
    "Statistics",
    "Transfers",
    "Location trackers",
    "Upload devices",
    "About and data sources",
  ]);
});

test("the map is large on the map home, smaller on a trip, hidden on account pages", async () => {
  const user = userEvent.setup();
  renderMobile("/");
  await tabs();
  const map = screen.getByTestId("mobile-map");
  expect(map).toHaveAttribute("data-size", "large");
  await user.click(screen.getByRole("button", { name: "Larger list" }));
  expect(map).toHaveAttribute("data-size", "small");
  await user.click(screen.getByRole("button", { name: "Larger map" }));
  expect(map).toHaveAttribute("data-size", "large");
  await user.click((await tabs()).getByRole("link", { name: "Trips" }));
  expect(map).toHaveAttribute("data-size", "small");
  await user.click((await tabs()).getByRole("link", { name: "Me" }));
  expect(map).toHaveAttribute("data-size", "none");
  // Hidden, not unmounted: MapLibre isn't rebuilt on every tab change.
  expect(screen.getByTestId("basemap")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Larger/ })).toBeNull();
});

test("the trip list's filters fold under the search box on a phone", async () => {
  const user = userEvent.setup();
  renderMobile("/trips?mode=drive&mode=flight&from=2024-01-01");
  const filters = await screen.findByRole("region", { name: "Trip filters" });
  expect(within(filters).getByRole("searchbox", { name: "Search trip titles" })).toBeVisible();
  const toggle = within(filters).getByRole("button", { name: "Filters · 2" });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(within(filters).queryByLabelText("From")).toBeNull();
  await user.click(toggle);
  expect(within(filters).getByLabelText("From")).toHaveValue("2024-01-01");
});
