/** The flights page (item 11): counts, grouping, and the review of suggested trips. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { FlightCandidateOut, MeOut } from "../api/generated";
import { ME } from "../test/fetch";
import { lastBody, renderAt, requests } from "../test/render";
import { EMPTY_MAP } from "../test/trips";

const MAP = { path: "/api/v1/trips/map", body: EMPTY_MAP };
const OVERVIEW = {
  path: "/api/v1/flights/overview",
  body: { records: 5, unmatched: 1, pending: 0, linked: 4, dismissed: 0, candidates: 1 },
};
const leg = (id: number, from: string, to: string, day: string) => ({
  id,
  sequence: id - 20,
  record_id: id + 100,
  start_utc: `2019-03-${day}T14:00:00Z`,
  start_tz: "UTC",
  time_precision: "exact",
  origin_iata: from,
  destination_iata: to,
  airline_name: "Synthetic Air",
  flight_number: `SY ${id}`,
  distance_m: 857_000,
  routed: true,
  timeline_segments: id === 21 ? 1 : 0,
});
const CANDIDATE: FlightCandidateOut = {
  id: 7,
  title: "MCI → DEN → MCI",
  status: "candidate",
  start_date: "2019-03-01",
  end_date: "2019-03-05",
  date_precision: "day",
  created_at: "2026-12-06T00:00:00Z",
  legs: [leg(21, "MCI", "DEN", "01"), leg(22, "DEN", "MCI", "05")],
};
const LIST = { path: "/api/v1/flights/candidates", body: [CANDIDATE] };

test("shows counts and a suggested trip with its legs", async () => {
  renderAt("/flights", [MAP, OVERVIEW, LIST]);
  const card = await screen.findByRole("listitem", { name: "Suggested trip MCI → DEN → MCI" });
  expect(within(card).getByText("MCI → DEN")).toBeInTheDocument();
  expect(within(card).getByText("in Timeline")).toBeInTheDocument();
  expect(within(card).getAllByText(/857 km/)).toHaveLength(2);
  expect(await screen.findByTestId("flight-counts")).toHaveTextContent("1 need attention");
  // Only between legs: one split point for two legs.
  expect(within(card).getAllByRole("button", { name: /Split after/ })).toHaveLength(1);
});

test("confirm, split and reject call the review endpoints", async () => {
  const user = userEvent.setup();
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const { fetchMock } = renderAt("/flights", [
    MAP,
    OVERVIEW,
    LIST,
    { method: "POST", path: "/api/v1/flights/candidates/7/confirm", body: CANDIDATE },
    { method: "POST", path: "/api/v1/flights/candidates/7/split", body: [CANDIDATE, CANDIDATE] },
    { method: "POST", path: "/api/v1/flights/candidates/7/reject", status: 204 },
  ]);
  await user.click(await screen.findByRole("button", { name: "Split after MCI → DEN" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/flights/candidates/7/split")).toEqual({
      after_leg_id: 21,
    }),
  );
  await user.click(screen.getByRole("button", { name: "Confirm MCI → DEN → MCI" }));
  await waitFor(() =>
    expect(requests(fetchMock)).toContain("POST /api/v1/flights/candidates/7/confirm"),
  );
  await user.click(screen.getByRole("button", { name: "Reject MCI → DEN → MCI" }));
  await waitFor(() =>
    expect(requests(fetchMock)).toContain("POST /api/v1/flights/candidates/7/reject"),
  );
});

test("group flights reports what it did", async () => {
  const user = userEvent.setup();
  renderAt("/flights", [
    MAP,
    OVERVIEW,
    { path: "/api/v1/flights/candidates", body: [] },
    {
      method: "POST",
      path: "/api/v1/flights/group",
      body: {
        matched: 1,
        legs_created: 3,
        trips_created: 1,
        candidates_created: 1,
        added_to_trips: 0,
        skipped_rejected: 0,
        arcs_added: 0,
        segments_linked: 2,
      },
    },
  ]);
  expect(await screen.findByText("No suggestions waiting.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Group flights" }));
  expect(await screen.findByTestId("group-result")).toHaveTextContent(
    "3 legs made, 1 matched to legs you had, 1 new suggestions, 1 trips from trip keys, 2 Timeline flights linked.",
  );
});

test("viewers don't group flights", async () => {
  renderAt("/flights", [MAP], { ...ME, role: "viewer" } as MeOut);
  expect(await screen.findByText("Viewers don't import flights.")).toBeInTheDocument();
});
