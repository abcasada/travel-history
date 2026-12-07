import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { AuthGate } from "../auth/AuthGate";
import { ME, type Route, stubFetch } from "../test/fetch";
import { BakeoffPage, emptyRuns, formatDelta, formatGap } from "./BakeoffPage";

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
    trip_comparison: "available",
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

function span(start: string, end: string, kind = "overnight") {
  return {
    kind,
    start,
    end,
    start_tz: "America/Chicago",
    end_tz: "America/Chicago",
    start_known: true,
    end_known: true,
    nights_away: kind === "day" ? 0 : 1,
    max_distance_km: 160.9,
  };
}

const TRIPS = {
  status: "ok",
  shared_from: "2026-10-01T00:00:00Z",
  shared_to: "2026-11-03T00:00:00Z",
  boundary_minutes: 30,
  matched: 1,
  missed_by_tracking: 1,
  missed_by_google: 0,
  boundary_differences: 1,
  no_trip_missed: false,
  rows: [
    {
      status: "matched",
      google: [span("2026-11-01T08:00:00-05:00", "2026-11-02T12:00:00-06:00")],
      tracking: [span("2026-11-01T08:20:00-05:00", "2026-11-02T14:00:00-06:00")],
      start_delta_s: 1200,
      end_delta_s: 7200,
      boundary_differs: true,
    },
    {
      status: "only_google",
      google: [span("2026-11-05T08:00:00-06:00", "2026-11-05T16:00:00-06:00", "day")],
      tracking: [],
      start_delta_s: null,
      end_delta_s: null,
      boundary_differs: false,
    },
  ],
};

test("shows the comparison summary and a row per day, newest first", async () => {
  renderPage([
    { path: "/api/v1/history/bakeoff", body: REPORT },
    { path: "/api/v1/history/bakeoff/trips", body: TRIPS },
  ]);
  expect(await screen.findByText("1 of 2 days")).toBeInTheDocument();
  expect(screen.getByText(/doesn't meet the rule yet/)).toBeInTheDocument();
  expect(screen.getByText(/at least 95 % of days, over at least 28 days/)).toBeInTheDocument();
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

test("the trip comparison lists misses and boundary differences", async () => {
  renderPage([
    { path: "/api/v1/history/bakeoff", body: REPORT },
    { path: "/api/v1/history/bakeoff/trips", body: TRIPS },
  ]);
  const section = await screen.findByRole("region", { name: "Trip comparison" });
  expect(
    await within(section).findByText(/Self-hosted tracking missed trips Google found/),
  ).toBeInTheDocument();
  const rows = within(section).getAllByRole("listitem");
  expect(rows.map((r) => r.getAttribute("data-status"))).toEqual(["matched", "only_google"]);
  expect(rows[0]).toHaveTextContent("Found by both (start or end more than 30 min apart)");
  expect(rows[0]).toHaveTextContent(
    "Self-hosted starts 20 min later and ends 2 h 00 min later than Google.",
  );
  expect(rows[0]).toHaveTextContent("1 night away");
  expect(rows[0]).toHaveTextContent("up to 100 mi from home");
  expect(rows[1]).toHaveTextContent("Self-hosted missed it");
  expect(rows[1]).toHaveTextContent("Day trip");
});

test("the trip comparison isn't fetched when it can't say anything", async () => {
  const fetchMock = renderPage([
    {
      path: "/api/v1/history/bakeoff",
      body: { ...REPORT, summary: { ...REPORT.summary, trip_comparison: "no_home_reference" } },
    },
  ]);
  const section = await screen.findByRole("region", { name: "Trip comparison" });
  expect(section).toHaveTextContent(/covered by a confirmed home/);
  expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/bakeoff/trips"))).toBe(false);
});

test("helpers", () => {
  expect(formatDelta(1200)).toBe("20 min later");
  expect(formatDelta(-3900)).toBe("1 h 05 min earlier");
  expect(formatDelta(20)).toBe("at the same time");
  expect(formatGap(5400)).toBe("1 h 30 min");
  expect(formatGap(600)).toBe("10 min");
  expect(emptyRuns([])).toEqual([]);
});
