/** The Homes page (item 16): timeline with gaps and overlaps, suggestions and their actions. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { MeOut } from "../api/generated";
import { ME, type Route } from "../test/fetch";
import { lastBody, renderAt, requests } from "../test/render";
import { makePeriod, PEOPLE } from "./fixtures";

const MINE = { ...ME, person_id: 7 } as MeOut;

const CHILDHOOD = makePeriod({
  id: 1,
  label: "Synthetic Farm",
  valid_from: "1985-01-01",
  valid_to: "1995-12-31",
});
const NOW = makePeriod({
  id: 2,
  label: "Synthetic Flat",
  valid_from: "2024-01-01",
  valid_to: null,
  from_precision: "day",
  to_precision: "day",
  source: "detected",
});
const SUGGESTION = makePeriod({
  id: 5,
  status: "suggested",
  source: "detected",
  label: "",
  near: "near Synthville, KS, US",
  valid_from: "2016-03-02",
  valid_to: "2023-12-31",
  from_precision: "approximate",
  to_precision: "day",
  evidence: {
    first_night: "2016-03-02",
    last_night: "2023-12-31",
    nights_here: 2400,
    known_nights: 2500,
    share: 0.96,
    move_gap: { last_night_before: "2016-02-20", first_night_here: "2016-03-02" },
  },
});
const VALIDATION = {
  person_id: 7,
  gaps: [{ after_id: 1, before_id: 2, start: "1996-01-01", end: "2023-12-31", days: 10227 }],
  overlaps: [],
  current_ids: [2],
};

function routes(rows = [CHILDHOOD, NOW, SUGGESTION], extra: Route[] = []): Route[] {
  // The first matching route answers, so `extra` can replace a default.
  return [
    ...extra,
    { path: "/api/v1/persons", body: PEOPLE },
    { path: "/api/v1/home-periods", body: rows },
    { path: "/api/v1/home-periods/validation", body: VALIDATION },
  ];
}

test("shows the timeline with its gap, the current home and the map pins", async () => {
  const { fetchMock } = renderAt("/homes", routes(), MINE);
  const tl = await screen.findByRole("region", { name: "Timeline" });
  const items = within(tl).getAllByRole("listitem");
  expect(items.map((li) => li.textContent?.slice(0, 18))).toEqual([
    expect.stringContaining("Synthetic Farm"),
    expect.stringContaining("Gap:"),
    expect.stringContaining("Synthetic Flat"),
  ]);
  expect(within(tl).getByText(/no home recorded for 10,227 days/)).toBeInTheDocument();
  expect(
    within(within(tl).getByRole("listitem", { name: "Home Synthetic Flat" })).getByText("Current"),
  ).toBeInTheDocument();
  expect(requests(fetchMock)).toContain(
    "GET /api/v1/home-periods?person=7&status=suggested&status=confirmed",
  );
  expect(requests(fetchMock)).toContain("GET /api/v1/home-periods/validation?person=7");
  // Two people to choose from; the pins of all three periods.
  expect(screen.getByLabelText("Whose homes")).toHaveValue("7");
  expect(await screen.findByTestId("source-home-periods")).toHaveAttribute("data-features", "3");
});

test("a home entered as an address only says it has no map pin", async () => {
  const typed = makePeriod({
    id: 3,
    label: "Synthetic Cottage",
    lat: null,
    lon: null,
    address: "SYNTHETIC 1 Main St",
  });
  renderAt("/homes", routes([CHILDHOOD, typed]), MINE);
  const tl = await screen.findByRole("region", { name: "Timeline" });
  const row = within(tl).getByRole("listitem", { name: "Home Synthetic Cottage" });
  expect(within(row).getByText("No map pin")).toBeInTheDocument();
  const pinned = within(tl).getByRole("listitem", { name: "Home Synthetic Farm" });
  expect(within(pinned).queryByText("No map pin")).not.toBeInTheDocument();
  expect(screen.getByText(/Only a home with a map pin/)).toBeInTheDocument();
});

test("a suggestion shows its evidence; confirm and reject send the status", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt(
    "/homes",
    routes(undefined, [
      { method: "PATCH", path: "/api/v1/home-periods/5", body: { ...SUGGESTION, status: "x" } },
    ]),
    MINE,
  );
  const card = await screen.findByRole("listitem", { name: /^Suggested Home about/ });
  expect(card).toHaveTextContent("near Synthville, KS, US");
  expect(card).toHaveTextContent(
    "Slept here 2,400 nights of the 2,500 nights with a known place (96 %).",
  );
  expect(card).toHaveTextContent(/Moved between .* the date is approximate/);

  await user.click(within(card).getByRole("button", { name: "Confirm" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "PATCH", "/api/v1/home-periods/5")).toEqual({
      status: "confirmed",
    }),
  );
  await user.click(within(card).getByRole("button", { name: "Reject" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "PATCH", "/api/v1/home-periods/5")).toEqual({ status: "rejected" }),
  );
  await user.click(within(card).getByRole("button", { name: "Edit" }));
  expect(screen.getByTestId("location")).toHaveTextContent("/homes/5/edit");
});

test("an overlap refused with 409 can be allowed on both periods", async () => {
  const user = userEvent.setup();
  let confirmed = 0;
  const { fetchMock } = renderAt(
    "/homes",
    routes(undefined, [
      {
        method: "PATCH",
        path: "/api/v1/home-periods/5",
        status: 409,
        body: () => {
          confirmed += 1;
          return {
            detail: "overlaps another confirmed period",
            conflicts: [{ id: 2, valid_from: "2024-01-01", valid_to: null }],
          };
        },
      },
      { method: "PATCH", path: "/api/v1/home-periods/2", body: NOW },
    ]),
    MINE,
  );
  const card = await screen.findByRole("listitem", { name: /^Suggested Home/ });
  await user.click(within(card).getByRole("button", { name: "Confirm" }));
  const offer = await within(card).findByRole("alert");
  expect(offer).toHaveTextContent(/This overlaps:\s*Synthetic Flat/);
  await user.click(within(offer).getByRole("button", { name: "Allow the overlap" }));
  await waitFor(() => expect(confirmed).toBe(2));
  expect(lastBody(fetchMock, "PATCH", "/api/v1/home-periods/2")).toEqual({
    overlap_allowed: true,
  });
  expect(lastBody(fetchMock, "PATCH", "/api/v1/home-periods/5")).toEqual({
    status: "confirmed",
    overlap_allowed: true,
  });
});

test("detect again queues a run and says so", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt(
    "/homes",
    routes(undefined, [
      { method: "POST", path: "/api/v1/home-periods/detect", status: 202, body: { queued: true } },
    ]),
    MINE,
  );
  await user.click(await screen.findByRole("button", { name: "Detect again" }));
  expect(await screen.findByText(/Looking for homes in your location history/)).toBeVisible();
  expect(requests(fetchMock)).toContain("POST /api/v1/home-periods/detect");
});

test("overlaps reported by validation are flagged on both periods", async () => {
  renderAt(
    "/homes",
    routes(undefined, [
      {
        path: "/api/v1/home-periods/validation",
        body: {
          ...VALIDATION,
          gaps: [],
          overlaps: [{ first_id: 1, second_id: 2, start: "1990-01-01", end: "1995-12-31" }],
          current_ids: [2, 1],
        },
      },
    ]),
    MINE,
  );
  const farm = await screen.findByRole("listitem", { name: "Home Synthetic Farm" });
  expect(farm).toHaveTextContent(/Overlaps Synthetic Flat from/);
  expect(screen.getByRole("listitem", { name: "Home Synthetic Flat" })).toHaveTextContent(
    /Overlaps Synthetic Farm/,
  );
  expect(screen.getByRole("note")).toHaveTextContent("2 homes have no end date");
});

test("a gap's link opens the editor with its dates; delete asks first", async () => {
  const user = userEvent.setup();
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const { fetchMock } = renderAt(
    "/homes",
    routes(undefined, [{ method: "DELETE", path: "/api/v1/home-periods/1", status: 204 }]),
    MINE,
  );
  await user.click(await screen.findByRole("button", { name: "Delete Synthetic Farm" }));
  await waitFor(() => expect(requests(fetchMock)).toContain("DELETE /api/v1/home-periods/1"));

  await user.click(screen.getByRole("button", { name: "Add a home for this gap" }));
  // The dates travel in router state, never in the URL.
  expect(await screen.findByTestId("location")).toHaveTextContent(/^\/homes\/new$/);
  const form = await screen.findByRole("form", { name: "Add a home" });
  expect(within(form).getByLabelText("From date")).toHaveValue("1996-01-01");
  expect(within(form).getByLabelText("To date")).toHaveValue("2023-12-31");
});

test("empty: says how to start; no person yet: offers Add me", async () => {
  renderAt(
    "/homes",
    [
      { path: "/api/v1/persons", body: [PEOPLE[0]] },
      { path: "/api/v1/home-periods", body: [] },
      {
        path: "/api/v1/home-periods/validation",
        body: { ...VALIDATION, gaps: [], current_ids: [] },
      },
    ],
    MINE,
  );
  expect(await screen.findByText(/No homes yet/)).toBeInTheDocument();
  expect(screen.queryByLabelText("Whose homes")).toBeNull();
});

test("an account without a person is offered Add me", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt("/homes", [
    { path: "/api/v1/persons", body: [] },
    { method: "POST", path: "/api/v1/me/person", status: 201, body: { ...ME, person_id: 7 } },
  ]);
  await user.click(await screen.findByRole("button", { name: "Add me" }));
  await waitFor(() => expect(requests(fetchMock)).toContain("POST /api/v1/me/person"));
});

test("a viewer sees no add, detect or edit controls", async () => {
  renderAt("/homes", routes([{ ...CHILDHOOD, editable: false }]), {
    ...MINE,
    role: "viewer",
  } as MeOut);
  expect(await screen.findByRole("listitem", { name: "Home Synthetic Farm" })).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Add a home" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Detect again" })).toBeNull();
  expect(screen.queryByRole("button", { name: /^Edit/ })).toBeNull();
});
