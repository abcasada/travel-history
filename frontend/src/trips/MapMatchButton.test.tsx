import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { MapMatchOut, MapMatchStateOut } from "../api/generated";
import { renderAt } from "../test/render";
import { EMPTY_MAP, makeDetail, makeLeg } from "../test/trips";
import { matchStatusText } from "./MapMatchButton";

const MAP = { path: "/api/v1/trips/map", body: EMPTY_MAP };
const MATCH = "/api/v1/legs/200/routes/match";

function attempt(over: Partial<MapMatchOut> = {}): MapMatchOut {
  return {
    id: 1,
    status: "queued",
    reason: "",
    trigger: "manual",
    route_id: null,
    stats: {},
    created_at: "2026-12-07T10:00:00Z",
    finished_at: null,
    ...over,
  };
}

function trip(legOver = {}) {
  return {
    path: "/api/v1/trips/10",
    body: makeDetail({
      legs: [
        makeLeg({
          start_utc: "2024-05-01T12:00:00Z",
          end_utc: "2024-05-01T14:00:00Z",
          current_route_id: 7,
          ...legOver,
        }),
      ],
    }),
  };
}

const state = (body: Omit<MapMatchStateOut, "gps_line_from_other"> & Partial<MapMatchStateOut>) => ({
  path: MATCH,
  body: { gps_line_from_other: false, ...body },
});

test("the points owner can match a drive leg; the button queues it and shows progress", async () => {
  const queued: MapMatchStateOut = {
    can_request: true,
    latest: attempt(),
    gps_line_from_other: false,
  };
  const { fetchMock } = renderAt("/trips/10", [
    MAP,
    trip(),
    state({ can_request: true, latest: null }),
    { path: MATCH, method: "POST", status: 202, body: queued },
  ]);
  const button = await screen.findByRole("button", { name: /Match Drive .* to roads/ });
  await userEvent.click(button);
  expect(await screen.findByText("Matching to roads…")).toBeInTheDocument();
  expect(
    fetchMock.mock.calls.some(
      ([url, init]) => String(url).endsWith(MATCH) && init?.method?.toUpperCase() === "POST",
    ),
  ).toBe(true);
  expect(screen.queryByRole("button", { name: /to roads/ })).not.toBeInTheDocument();
});

test("others see neither the button nor an attempt", async () => {
  renderAt("/trips/10", [MAP, trip(), state({ can_request: false, latest: null })]);
  await screen.findByText(/Drive/);
  await waitFor(() =>
    expect(screen.queryByRole("button", { name: /to roads/ })).not.toBeInTheDocument(),
  );
});

test("a failed match says why and can be asked again", async () => {
  renderAt("/trips/10", [
    MAP,
    trip(),
    state({ can_request: true, latest: attempt({ status: "failed", reason: "outside_coverage" }) }),
  ]);
  expect(
    await screen.findByText("Couldn't match to roads: it's outside the road data"),
  ).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /to roads/ })).toBeInTheDocument();
});

test("a leg already on its matched version shows no button", async () => {
  renderAt("/trips/10", [
    MAP,
    trip(),
    state({
      can_request: true,
      latest: attempt({ status: "matched", route_id: 7, stats: { gaps: 2 } }),
    }),
  ]);
  expect(
    await screen.findByText("Matched to roads; 2 gaps kept as straight GPS lines"),
  ).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /to roads/ })).not.toBeInTheDocument();
});

test("a GPS line from someone else's history says why it isn't matched automatically", async () => {
  renderAt("/trips/10", [
    MAP,
    trip(),
    state({ can_request: true, latest: null, gps_line_from_other: true }),
  ]);
  expect(
    await screen.findByText(/came from someone else's location history/),
  ).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /to roads/ })).toBeInTheDocument();
});

test("flight legs don't ask", async () => {
  const { fetchMock } = renderAt("/trips/10", [MAP, trip({ mode: "flight" })]);
  await screen.findByText(/Flight/);
  expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/routes/match"))).toBe(false);
});

test("status texts", () => {
  expect(matchStatusText(attempt({ status: "matched", stats: { gaps: 1 } }))).toBe(
    "Matched to roads; 1 gap kept as straight GPS lines",
  );
  expect(matchStatusText(attempt({ status: "failed", reason: "unavailable" }))).toMatch(
    /tried again tonight/,
  );
});
