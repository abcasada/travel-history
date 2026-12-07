/** Distances and flights on the statistics page (item 29, D-210): totals by mode, vehicle and
 * year, legs without a route named, miles or kilometres, flight counts, longest/shortest,
 * the lists, and the airports on the map. SYNTHETIC data. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { DistanceStatsOut, FlightStatsOut, MeOut } from "../api/generated";
import { SAVE_DELAY_MS } from "../prefs/usePreference";
import { ME } from "../test/fetch";
import { renderAt, requests } from "../test/render";

const MEMBER = { ...ME, person_id: 5 } as MeOut;
const MILE = 1609.344;

function distances(url: string): DistanceStatsOut {
  const year = new URL(url).searchParams.get("year");
  return {
    person: { id: 5, display_name: "Synthetic Member" },
    year: year ? Number(year) : null,
    total_m: 1500 * MILE,
    legs: 4,
    by_mode: [
      { mode: "flight", distance_m: 1200 * MILE, legs: 2 },
      { mode: "drive", distance_m: 300 * MILE, legs: 2 },
    ],
    by_vehicle: [
      { vehicle_id: 3, name: "Synthetic wagon", distance_m: 250 * MILE, legs: 1 },
      { vehicle_id: null, name: "Vehicles you can't see", distance_m: 50 * MILE, legs: 1 },
    ],
    by_year: [
      { year: 2021, distance_m: 1000 * MILE, legs: 3 },
      { year: 2018, distance_m: 500 * MILE, legs: 1 },
    ],
    excluded: { legs: 2, by_mode: [{ mode: "train", legs: 2 }] },
    years: [2021, 2018],
  };
}

const FLIGHTS: FlightStatsOut = {
  person: { id: 5, display_name: "Synthetic Member" },
  year: null,
  flights: 3,
  distance_m: 1200 * MILE,
  measured: 2,
  airports: [
    {
      id: 1,
      code: "SYA",
      name: "Synthetic Alpha International",
      municipality: "Alphaville",
      country: "XA",
      lon: -97,
      lat: 38,
      departures: 1,
      arrivals: 1,
      visits: 2,
    },
    {
      id: 2,
      code: "SYB",
      name: "Synthetic Beta Field",
      municipality: "",
      country: "XB",
      lon: -90,
      lat: 40,
      departures: 1,
      arrivals: 1,
      visits: 2,
    },
  ],
  airlines: [
    { id: 7, name: "Synthetic Air", code: "SY", flights: 2 },
    { id: null, name: "Not recorded", code: "", flights: 1 },
  ],
  aircraft: [{ id: null, name: "Not recorded", code: "", flights: 3 }],
  cabin_classes: [
    { cabin_class: "economy", label: "Economy", flights: 2 },
    { cabin_class: "", label: "Not recorded", flights: 1 },
  ],
  routes: [{ airports: ["SYA", "SYB"], distance_m: 600 * MILE, flights: 2 }],
  longest: {
    leg_id: 41,
    trip_id: 11,
    date: "2021-03-04",
    origin: "SYA",
    destination: "SYB",
    flight_number: "SY 12",
    distance_m: 600 * MILE,
  },
  shortest: {
    leg_id: 42,
    trip_id: 12,
    date: "2018-07-01",
    origin: "SYB",
    destination: "SYA",
    flight_number: "",
    distance_m: 600 * MILE,
  },
  years: [2021, 2018],
};

const ROUTES = [
  { path: "/api/v1/persons", body: [] },
  {
    path: "/api/v1/stats/territories",
    body: {
      person: { id: 5, display_name: "Synthetic Member" },
      mode: "through",
      year: null,
      counts: { country: 0, region: 0, county: 0 },
      countries: [],
      regions: [],
      counties: [],
      years: [2019],
      pending: 0,
      boundaries_loaded: true,
    },
  },
  { path: "/api/v1/stats/territories/shapes", body: [] },
  { path: "/api/v1/stats/distances", body: distances },
  { path: "/api/v1/stats/flights", body: FLIGHTS },
  { path: "/api/v1/preferences", body: {} },
  { method: "PUT", path: "/api/v1/preferences/distance_unit", body: { distance_unit: "km" } },
];

test("distances by mode, vehicle and year, and the legs left out", async () => {
  renderAt("/stats", ROUTES, MEMBER);
  expect(await screen.findByTestId("distance-total")).toHaveTextContent("1,500 mi");
  const modes = screen.getByRole("list", { name: "By mode" });
  expect(within(modes).getAllByRole("listitem")[0]).toHaveTextContent("Flight1,200 mi");
  // Each vehicle links to its page; vehicles the reader can't see are one row without a link.
  const vehicles = within(screen.getByRole("list", { name: "By vehicle" }));
  expect(vehicles.getByRole("link", { name: "Synthetic wagon" })).toHaveAttribute(
    "href",
    "/vehicles/3",
  );
  expect(vehicles.getByText("Vehicles you can't see").closest("a")).toBeNull();
  expect(
    screen.getByText(/2 legs have no saved route and aren't counted \(2 train\)/),
  ).toBeInTheDocument();
  // The year filter offers the years of every section.
  const years = within(screen.getByRole("combobox", { name: "Year" }))
    .getAllByRole("option")
    .map((o) => o.textContent);
  expect(years).toEqual(["All years", "2021", "2019", "2018"]);
});

test("a year bar filters the page; units switch and are saved", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt("/stats", ROUTES, MEMBER);
  const byYear = await screen.findByRole("list", { name: "By year" });
  await user.click(within(byYear).getByRole("button", { name: /2018/ }));
  expect(screen.getByTestId("location")).toHaveTextContent("/stats?year=2018");
  await waitFor(() =>
    expect(requests(fetchMock)).toContain("GET /api/v1/stats/distances?year=2018"),
  );
  expect(requests(fetchMock)).toContain("GET /api/v1/stats/flights?year=2018");

  await user.click(screen.getByRole("button", { name: "Kilometres" }));
  expect(await screen.findByTestId("distance-total")).toHaveTextContent("2,414 km");
  expect(screen.getByTestId("flight-distance")).toHaveTextContent("1,931 km");
  // The preference save is debounced: wait the debounce plus waitFor's usual second.
  await waitFor(
    () => expect(requests(fetchMock)).toContain("PUT /api/v1/preferences/distance_unit"),
    { timeout: SAVE_DELAY_MS + 1000 },
  );
});

test("flight counts, extremes, lists and the airports on the map", async () => {
  renderAt("/stats", ROUTES, MEMBER);
  expect(await screen.findByTestId("flight-flights")).toHaveTextContent("3");
  expect(screen.getByTestId("flight-airports")).toHaveTextContent("2");
  expect(screen.getByTestId("flight-airlines")).toHaveTextContent("1");
  expect(screen.getByText(/1 of the flights has no airports/)).toBeInTheDocument();
  const longest = screen.getByTestId("flight-longest");
  expect(within(longest).getByRole("link", { name: "SYA → SYB" })).toHaveAttribute(
    "href",
    "/trips/11",
  );
  expect(longest).toHaveTextContent("SY 12");
  expect(
    within(screen.getByRole("list", { name: "Airlines" })).getByText("Synthetic Air (SY)"),
  ).toBeInTheDocument();
  expect(
    within(screen.getByRole("list", { name: "Routes" })).getByText(/SYA ⇄ SYB · 600 mi/),
  ).toBeInTheDocument();
  expect(
    within(screen.getByRole("list", { name: "Cabin classes" })).getByText("Economy"),
  ).toBeInTheDocument();
  expect(await screen.findByTestId("source-stats-airports")).toHaveAttribute("data-features", "2");
  expect(screen.getByTestId("layer-stats-airports-circles")).toBeInTheDocument();
});

test("no flights says so", async () => {
  renderAt(
    "/stats",
    [
      ...ROUTES.filter((r) => r.path !== "/api/v1/stats/flights"),
      {
        path: "/api/v1/stats/flights",
        body: { ...FLIGHTS, flights: 0, measured: 0, airports: [], longest: null, shortest: null },
      },
    ],
    MEMBER,
  );
  expect(await screen.findByText("No flights.")).toBeInTheDocument();
  expect(screen.queryByTestId("source-stats-airports")).not.toBeInTheDocument();
});
