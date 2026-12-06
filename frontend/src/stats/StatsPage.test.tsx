/** The statistics page (item 28, D-180): counts, lists with first visits, filters in the URL,
 * and the choropleth on the map. SYNTHETIC data. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { MeOut, TerritoryOut, TerritoryStatsOut } from "../api/generated";
import { ME } from "../test/fetch";
import { renderAt, requests } from "../test/render";

const MEMBER = { ...ME, person_id: 5 } as MeOut;

const territory = (code: string, name: string, extra: Partial<TerritoryOut> = {}) => ({
  code,
  name,
  country_code: "US",
  region_code: "",
  first_date: "2019-06-02",
  last_date: "2019-06-04",
  first_ever: "2019-06-02",
  trip_ids: [11, 12],
  ...extra,
});

function body(url: string): TerritoryStatsOut {
  const params = new URL(url).searchParams;
  const year = params.get("year");
  return {
    person: { id: Number(params.get("person_id") ?? 5), display_name: "Synthetic Member" },
    mode: params.get("mode") === "stopped" ? "stopped" : "through",
    year: year ? Number(year) : null,
    counts: { country: 1, region: 2, county: 1 },
    countries: [territory("US", "Synthetic States")],
    regions: [
      territory("US-KS", "Kansas", { first_ever: "2017-01-01" }),
      territory("US-MO", "Missouri", { trip_ids: [12] }),
    ],
    counties: [territory("20173", "Synth Sedgwick County", { region_code: "US-KS" })],
    years: [2019, 2017],
    pending: 0,
    boundaries_loaded: true,
  };
}

const PERSONS = {
  path: "/api/v1/persons",
  body: [
    {
      id: 5,
      display_name: "Synthetic Member",
      visibility: "family",
      is_me: true,
      has_account: true,
      can_edit: true,
      manages: true,
    },
    {
      id: 9,
      display_name: "Synthetic Kid",
      visibility: "family",
      is_me: false,
      has_account: false,
      can_edit: true,
      manages: true,
    },
  ],
};
const STATS = { path: "/api/v1/stats/territories", body };
const SHAPES = {
  path: "/api/v1/stats/territories/shapes",
  body: [
    {
      code: "US",
      name: "Synthetic States",
      trips: 2,
      geometry: {
        type: "MultiPolygon",
        coordinates: [
          [
            [
              [-102, 37],
              [-94, 37],
              [-94, 40],
              [-102, 37],
            ],
          ],
        ],
      },
    },
  ],
};

test("shows the counts, the first visits and the map layer", async () => {
  const { fetchMock } = renderAt("/stats", [PERSONS, STATS, SHAPES], MEMBER);
  expect(await screen.findByTestId("count-country")).toHaveTextContent("1");
  expect(screen.getByTestId("count-region")).toHaveTextContent("2");
  const list = screen.getByRole("list", { name: "Countries" });
  expect(within(list).getByText("Synthetic States")).toBeInTheDocument();
  expect(within(list).getByRole("link", { name: "2 trips" })).toHaveAttribute("href", "/trips/11");
  expect(await screen.findByTestId("source-stats-territories")).toHaveAttribute(
    "data-features",
    "1",
  );
  expect(screen.getByTestId("layer-stats-territories-fill")).toBeInTheDocument();
  expect(requests(fetchMock)).toContain("GET /api/v1/stats/territories?mode=through");
  expect(requests(fetchMock)).toContain(
    "GET /api/v1/stats/territories/shapes?mode=through&level=country",
  );
});

test("levels, mode, year and person are in the URL and the requests", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt("/stats", [PERSONS, STATS, SHAPES], MEMBER);
  await user.click(await screen.findByRole("tab", { name: /States and provinces/ }));
  const regions = screen.getByRole("list", { name: "States and provinces" });
  expect(within(regions).getByText("Missouri")).toBeInTheDocument();
  expect(within(regions).getByRole("link", { name: "1 trip" })).toBeInTheDocument();
  expect(screen.getByTestId("location")).toHaveTextContent("/stats?level=region");

  await user.click(screen.getByRole("radio", { name: "Stopped in" }));
  await user.selectOptions(screen.getByRole("combobox", { name: "Year" }), "2019");
  await user.selectOptions(screen.getByRole("combobox", { name: "Person" }), "Synthetic Kid");
  await waitFor(() =>
    expect(requests(fetchMock)).toContain(
      "GET /api/v1/stats/territories?person_id=9&year=2019&mode=stopped",
    ),
  );
  expect(requests(fetchMock)).toContain(
    "GET /api/v1/stats/territories/shapes?person_id=9&year=2019&mode=stopped&level=region",
  );
  // Kansas was first visited in 2017: not new in 2019; Missouri was.
  const rows = within(screen.getByRole("list", { name: "States and provinces" })).getAllByRole(
    "listitem",
  );
  expect(rows[0]).not.toHaveTextContent("new");
  expect(rows[1]).toHaveTextContent("new");
});

test("says when trips are still being counted", async () => {
  renderAt(
    "/stats",
    [PERSONS, SHAPES, { path: STATS.path, body: (url: string) => ({ ...body(url), pending: 2 }) }],
    MEMBER,
  );
  expect(await screen.findByText("Updating 2 trips…")).toBeInTheDocument();
});

test("an account without a person is asked to choose one", async () => {
  const { fetchMock } = renderAt("/stats", [PERSONS, STATS, SHAPES]);
  expect(await screen.findByText(/isn't linked to a person yet/)).toBeInTheDocument();
  expect(requests(fetchMock).filter((r) => r.includes("/stats/"))).toEqual([]);
});
