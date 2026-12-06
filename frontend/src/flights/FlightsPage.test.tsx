/** The flights page (item 11): counts, grouping, and a link to the review queue (item 19). */
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { MeOut } from "../api/generated";
import { ME } from "../test/fetch";
import { renderAt } from "../test/render";
import { EMPTY_MAP } from "../test/trips";

const MAP = { path: "/api/v1/trips/map", body: EMPTY_MAP };
const OVERVIEW = {
  path: "/api/v1/flights/overview",
  body: { records: 5, unmatched: 1, pending: 0, linked: 4, dismissed: 0, candidates: 1 },
};
test("shows counts and hands the suggested trips to the review queue", async () => {
  const user = userEvent.setup();
  renderAt("/flights", [MAP, OVERVIEW]);
  expect(await screen.findByTestId("flight-counts")).toHaveTextContent("1 need attention");
  expect(screen.getByText(/1 suggested trip waits in the review queue/)).toBeInTheDocument();
  await user.click(screen.getByRole("link", { name: "Review flight suggestions" }));
  await waitFor(() =>
    expect(screen.getByTestId("location")).toHaveTextContent("/review?source=flight_import"),
  );
});

test("group flights reports what it did", async () => {
  const user = userEvent.setup();
  renderAt("/flights", [
    MAP,
    { ...OVERVIEW, body: { ...OVERVIEW.body, candidates: 0 } },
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
