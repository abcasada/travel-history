/** The home editor (item 16): manual entry, editing a suggestion, validation and overlaps. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { MeOut } from "../api/generated";
import { hasUnsavedInput } from "../auth/unsaved";
import { ME, type Route } from "../test/fetch";
import { lastBody, renderAt, requests } from "../test/render";
import { makePeriod, PEOPLE } from "./fixtures";
import { useHomePin } from "./store";

const MINE = { ...ME, person_id: 7 } as MeOut;
const CITY = {
  id: 9000001,
  name: "Synthville",
  admin1: "Kansas",
  admin1_code: "KS",
  country_code: "US",
  country: "United States",
  feature_code: "PPL",
  timezone: "America/Chicago",
  population: 48000,
  lon: -97.5,
  lat: 37.5,
};
const SUGGESTION = makePeriod({
  id: 5,
  status: "suggested",
  source: "detected",
  valid_from: "2016-03-02",
  valid_to: "2023-12-31",
  from_precision: "approximate",
  to_precision: "day",
});

function routes(extra: Route[] = []): Route[] {
  return [
    ...extra,
    { path: "/api/v1/persons", body: PEOPLE },
    { path: "/api/v1/reference/places", body: [CITY] },
    { path: "/api/v1/home-periods", body: [SUGGESTION] },
    { path: "/api/v1/home-periods/validation", body: { gaps: [], overlaps: [], current_ids: [] } },
  ];
}

beforeEach(() => useHomePin.setState({ pin: null, focus: 0 }));

test("a childhood home by town and years, long before any data", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt(
    "/homes/new",
    routes([{ method: "POST", path: "/api/v1/home-periods", status: 201, body: SUGGESTION }]),
    MINE,
  );
  const form = await screen.findByRole("form", { name: "Add a home" });
  await user.type(within(form).getByLabelText("Name"), "Synthetic Farm");
  await user.type(within(form).getByLabelText("Find a town or city"), "Synth");
  await user.click(await within(form).findByRole("button", { name: /^Synthville, Kansas/ }));
  expect(within(form).getByTestId("home-pin")).toHaveTextContent("near Synthville, KS");
  // The map shows a draggable pin there.
  const marker = await screen.findByTestId("marker");
  expect(marker).toHaveAttribute("data-lon", "-97.5");
  expect(hasUnsavedInput()).toBe(true);

  // Years are the default precision for a new home.
  await user.type(within(form).getByLabelText("From year"), "1985");
  await user.type(within(form).getByLabelText("To year"), "1995");
  await user.click(within(form).getByRole("button", { name: "Save" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/home-periods")).toEqual({
      person_id: 7,
      lon: -97.5,
      lat: 37.5,
      address: "",
      label: "Synthetic Farm",
      valid_from: "1985-01-01",
      valid_to: "1995-12-31",
      from_precision: "year",
      to_precision: "year",
      kind: "home",
      overlap_allowed: false,
    }),
  );
  await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/homes?person=7"));
  // Closing the editor forgets the pin.
  expect(useHomePin.getState().pin).toBeNull();
});

test("validation: a place and dates are needed, and the end can't be before the start", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt("/homes/new", routes(), MINE);
  const form = await screen.findByRole("form", { name: "Add a home" });
  await user.click(within(form).getByRole("button", { name: "Save" }));
  expect(within(form).getByText("Put a pin on the map or type an address.")).toBeInTheDocument();
  expect(within(form).getByText(/Enter a year, like 1990, or tick "Start unknown"/)).toBeVisible();

  await user.type(within(form).getByLabelText("Address"), "1 Synthetic Lane");
  await user.type(within(form).getByLabelText("From year"), "1995");
  await user.type(within(form).getByLabelText("To year"), "1990");
  await user.click(within(form).getByRole("button", { name: "Save" }));
  expect(within(form).getByText("The end is before the start.")).toBeInTheDocument();
  expect(requests(fetchMock).some((r) => r.startsWith("POST"))).toBe(false);
});

test("a current home for someone you manage: an address, a month start and no end", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt(
    "/homes/new",
    routes([{ method: "POST", path: "/api/v1/home-periods", status: 201, body: SUGGESTION }]),
    MINE,
  );
  const form = await screen.findByRole("form", { name: "Add a home" });
  await user.type(within(form).getByLabelText("Address"), "1 Synthetic Lane");
  await user.selectOptions(within(form).getByLabelText("From precision"), "month");
  await user.type(within(form).getByLabelText("From month"), "2024-02");
  await user.click(within(form).getByLabelText("Still there"));
  await user.selectOptions(within(form).getByLabelText("Whose home"), "8");
  await user.click(within(form).getByRole("button", { name: "Save" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/home-periods")).toMatchObject({
      person_id: 8,
      lon: null,
      lat: null,
      address: "1 Synthetic Lane",
      valid_from: "2024-02-01",
      from_precision: "month",
      valid_to: null,
    }),
  );
});

test("editing a suggestion: unchanged confirms it; a change sends only what changed", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt(
    "/homes/5/edit",
    routes([{ method: "PATCH", path: "/api/v1/home-periods/5", body: SUGGESTION }]),
    MINE,
  );
  const form = await screen.findByRole("form", { name: "Check the suggested home" });
  expect(requests(fetchMock)).toContain(
    "GET /api/v1/home-periods?status=suggested&status=confirmed&status=rejected",
  );
  expect(within(form).getByTestId("home-pin")).toHaveTextContent("near Synthetic Town, KS, US");
  expect(await screen.findByTestId("marker")).toHaveAttribute("data-lat", "37.69");
  expect(within(form).getByLabelText("From date")).toHaveValue("2016-03-02");
  expect(within(form).getByLabelText("From precision")).toHaveValue("approximate");

  await user.selectOptions(within(form).getByLabelText("To precision"), "year");
  expect(within(form).getByLabelText("To year")).toHaveValue(2023);
  await user.clear(within(form).getByLabelText("To year"));
  await user.type(within(form).getByLabelText("To year"), "2022");
  // The pin dragged on the map (the layer writes the shared store).
  useHomePin.getState().setPin({ lon: -97.4, lat: 37.7 });
  await user.click(within(form).getByRole("button", { name: "Confirm" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "PATCH", "/api/v1/home-periods/5")).toEqual({
      valid_to: "2022-12-31",
      to_precision: "year",
      lon: -97.4,
      lat: 37.7,
      status: "confirmed",
    }),
  );
});

test("an unchanged suggestion is confirmed by saving", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt(
    "/homes/5/edit",
    routes([{ method: "PATCH", path: "/api/v1/home-periods/5", body: SUGGESTION }]),
    MINE,
  );
  const form = await screen.findByRole("form", { name: "Check the suggested home" });
  expect(hasUnsavedInput()).toBe(false);
  await user.click(within(form).getByRole("button", { name: "Confirm" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "PATCH", "/api/v1/home-periods/5")).toEqual({
      status: "confirmed",
    }),
  );
});

test("a 409 on save names the overlap and can allow it on both", async () => {
  const user = userEvent.setup();
  let posts = 0;
  const { fetchMock } = renderAt(
    "/homes/new",
    routes([
      {
        method: "POST",
        path: "/api/v1/home-periods",
        status: 409,
        body: () => {
          posts += 1;
          return {
            detail: "overlaps another confirmed period",
            conflicts: [{ id: 3, valid_from: "1990-01-01", valid_to: "1999-12-31" }],
          };
        },
      },
      { method: "PATCH", path: "/api/v1/home-periods/3", body: SUGGESTION },
    ]),
    MINE,
  );
  const form = await screen.findByRole("form", { name: "Add a home" });
  await user.type(within(form).getByLabelText("Address"), "1 Synthetic Lane");
  await user.type(within(form).getByLabelText("From year"), "1985");
  await user.type(within(form).getByLabelText("To year"), "1995");
  await user.click(within(form).getByRole("button", { name: "Save" }));
  const offer = await within(form).findByRole("alert");
  expect(offer).toHaveTextContent("This overlaps:");
  await user.click(within(offer).getByRole("button", { name: "Allow the overlap" }));
  await waitFor(() => expect(posts).toBe(2));
  expect(lastBody(fetchMock, "PATCH", "/api/v1/home-periods/3")).toEqual({
    overlap_allowed: true,
  });
  expect(lastBody(fetchMock, "POST", "/api/v1/home-periods")).toMatchObject({
    overlap_allowed: true,
  });
  expect(within(form).getByLabelText(/May overlap other homes/)).toBeChecked();
});

test("unknown or not editable periods say so", async () => {
  renderAt("/homes/99/edit", routes(), MINE);
  expect(
    await screen.findByText("This home doesn't exist or isn't shared with you."),
  ).toBeVisible();
});

test("someone else's shared period can't be edited", async () => {
  renderAt(
    "/homes/5/edit",
    routes([{ path: "/api/v1/home-periods", body: [{ ...SUGGESTION, editable: false }] }]),
    MINE,
  );
  expect(await screen.findByText("You can't edit this home.")).toBeVisible();
});
