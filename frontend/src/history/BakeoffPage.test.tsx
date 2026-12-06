import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { AuthGate } from "../auth/AuthGate";
import { ME, type Route, stubFetch } from "../test/fetch";
import { BakeoffPage, emptyRuns, formatGap } from "./BakeoffPage";

function row(source: string, covered: number, points = 10) {
  return {
    source,
    points,
    hours_with_points: covered,
    hours_covered: covered,
    empty_count: 24 - covered,
    longest_gap_s: 5400,
  };
}

const REPORT = {
  days: [
    {
      day: "2026-11-01",
      tz: "America/Chicago",
      tz_source: "home",
      hours_in_day: 25,
      sources: [row("google", 20), row("tracking", 25), row("owntracks", 25, 2000)],
    },
    {
      day: "2026-11-02",
      tz: "America/Chicago",
      tz_source: "home",
      hours_in_day: 24,
      sources: [row("google", 22), row("tracking", 12)],
    },
  ],
  summary: {
    first_tracking_day: "2026-11-01",
    days_compared: 2,
    days_tracking_ok: 1,
    share: 0.5,
    meets_rule: false,
    required_share: 0.95,
    required_days: 28,
    trip_comparison: "pending",
  },
  computed_at: "2026-11-03T04:37:00Z",
};

const DETAIL = {
  day: "2026-11-02",
  tz: "America/Chicago",
  day_start: "2026-11-02T00:00:00-06:00",
  hours_in_day: 24,
  sources: [
    { source: "google", empty_hours: [{ hour: 3, start: "2026-11-02T03:00:00-06:00" }] },
    {
      source: "tracking",
      empty_hours: [
        { hour: 1, start: "2026-11-02T01:00:00-06:00" },
        { hour: 2, start: "2026-11-02T02:00:00-06:00" },
        { hour: 5, start: "2026-11-02T05:00:00-06:00" },
      ],
    },
  ],
};

function renderPage(routes: Route[]) {
  const fetchMock = stubFetch([
    { path: "/api/v1/me", body: ME },
    { path: "/api/v1/preferences", body: { time_zone: "America/Chicago" } },
    ...routes,
  ]);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/history/bakeoff"]}>
        <AuthGate>
          <BakeoffPage />
        </AuthGate>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return fetchMock;
}

test("shows the comparison summary and a row per day, newest first", async () => {
  renderPage([{ path: "/api/v1/history/bakeoff", body: REPORT }]);
  expect(await screen.findByText("1 of 2 days")).toBeInTheDocument();
  expect(screen.getByText(/doesn't meet the rule yet/)).toBeInTheDocument();
  expect(screen.getByText(/at least 95 % of days, over at least 28 days/)).toBeInTheDocument();
  expect(screen.getByText(/Trip comparison/)).toBeInTheDocument();
  const days = document.querySelectorAll("li[data-day]");
  expect([...days].map((d) => d.getAttribute("data-day"))).toEqual(["2026-11-02", "2026-11-01"]);
  // The DST day has 25 hours.
  expect(screen.getByText("25/25 h · 10 pts")).toBeInTheDocument();
  expect(screen.getByText("12/24 h · 10 pts")).toBeInTheDocument();
});

test("empty hours load on demand", async () => {
  const user = userEvent.setup();
  const fetchMock = renderPage([
    { path: "/api/v1/history/bakeoff", body: REPORT },
    { path: "/api/v1/history/bakeoff/days/2026-11-02", body: DETAIL },
  ]);
  const buttons = await screen.findAllByRole("button", { name: "Empty hours" });
  const dayCalls = () =>
    fetchMock.mock.calls.filter(([url]) => String(url).includes("/bakeoff/days/")).length;
  expect(dayCalls()).toBe(0);
  const first = buttons[0];
  if (!first) throw new Error("no day rows");
  await user.click(first);
  expect(await screen.findByText(/empty 01:00, 2 h; 05:00/)).toBeInTheDocument();
  expect(screen.getByText(/empty 03:00/)).toBeInTheDocument();
  expect(dayCalls()).toBe(1);
});

test("recompute posts the range", async () => {
  const user = userEvent.setup();
  const fetchMock = renderPage([
    { path: "/api/v1/history/bakeoff", body: REPORT },
    { method: "POST", path: "/api/v1/history/bakeoff/refresh", body: { days: 2, rows: 5 } },
  ]);
  await user.click(await screen.findByRole("button", { name: "Recompute" }));
  await waitFor(() =>
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) => String(url).includes("/bakeoff/refresh") && init?.method === "POST",
      ),
    ).toBe(true),
  );
  const [, init] = fetchMock.mock.calls.find(([url]) => String(url).includes("/refresh")) ?? [];
  expect(Object.keys(JSON.parse(String(init?.body)))).toEqual(["from", "to"]);
});

test("stores the browser's zone when the account has none", async () => {
  const fetchMock = stubFetch([
    { path: "/api/v1/me", body: ME },
    { path: "/api/v1/preferences", body: {} },
    { method: "PUT", path: "/api/v1/preferences/time_zone", body: {} },
    { path: "/api/v1/history/bakeoff", body: { ...REPORT, days: [] } },
  ]);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <AuthGate>
          <BakeoffPage />
        </AuthGate>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  expect(await screen.findByText(/No coverage in this range/)).toBeInTheDocument();
  await waitFor(() =>
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) => String(url).includes("/preferences/time_zone") && init?.method === "PUT",
      ),
    ).toBe(true),
  );
});

test("helpers", () => {
  expect(formatGap(5400)).toBe("1 h 30 min");
  expect(formatGap(600)).toBe("10 min");
  expect(emptyRuns([])).toEqual([]);
});
