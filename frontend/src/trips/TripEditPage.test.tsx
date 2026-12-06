import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useMapStore } from "../map/store";
import { ME } from "../test/fetch";
import { lastBody, renderAt, requests } from "../test/render";
import { EMPTY_MAP, makeDetail, makeLeg, makeParticipant, makeStop } from "../test/trips";

const COMMON = [
  { path: "/api/v1/trips/map", body: EMPTY_MAP },
  {
    path: "/api/v1/purposes",
    body: [
      { id: 2, name: "Vacation", default_visibility: "participants", sort: 1, archived: false },
    ],
  },
  {
    path: "/api/v1/persons",
    body: [
      {
        id: 7,
        display_name: "Synthetic Parent",
        visibility: "family",
        is_me: false,
        has_account: true,
        can_edit: false,
      },
    ],
  },
];

test("creating a trip checks the fields, then opens its editor", async () => {
  const user = userEvent.setup();
  const created = makeDetail({ id: 42, title: "Synthetic road trip" });
  const { fetchMock } = renderAt("/trips/new", [
    ...COMMON,
    { method: "POST", path: "/api/v1/trips", status: 201, body: created },
    { path: "/api/v1/trips/42", body: created },
  ]);
  await user.click(await screen.findByRole("button", { name: "Create trip" }));
  expect(screen.getByText("Give the trip a title.")).toBeInTheDocument();
  expect(requests(fetchMock).some((r) => r.startsWith("POST"))).toBe(false);

  await user.type(screen.getByLabelText("Title"), "Synthetic road trip");
  await user.type(screen.getByLabelText("Start date"), "2024-06-01");
  await user.clear(screen.getByLabelText("End date"));
  await user.type(screen.getByLabelText("End date"), "2024-05-30");
  await user.click(screen.getByRole("button", { name: "Create trip" }));
  expect(screen.getByText("The end can't be before the start.")).toBeInTheDocument();

  await user.clear(screen.getByLabelText("End date"));
  await user.type(screen.getByLabelText("End date"), "2024-06-04");
  await user.selectOptions(await screen.findByLabelText("Purpose"), "Vacation");
  await user.click(screen.getByRole("button", { name: "Create trip" }));
  await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/trips/42/edit"));
  // No visibility chosen: the server applies the purpose's default.
  expect(lastBody(fetchMock, "POST", "/api/v1/trips")).toEqual({
    title: "Synthetic road trip",
    start_date: "2024-06-01",
    end_date: "2024-06-04",
    purpose_id: 2,
    notes: "",
  });
  expect(await screen.findByRole("heading", { name: "Edit trip" })).toBeInTheDocument();
});

test("server validation errors show next to their field", async () => {
  const user = userEvent.setup();
  renderAt("/trips/new", [
    ...COMMON,
    {
      method: "POST",
      path: "/api/v1/trips",
      status: 422,
      body: { detail: [{ loc: ["body", "payload", "title"], msg: "Title is too long" }] },
    },
  ]);
  await user.type(await screen.findByLabelText("Title"), "x");
  await user.type(screen.getByLabelText("Start date"), "2024-06-01");
  await user.click(screen.getByRole("button", { name: "Create trip" }));
  expect(await screen.findByText("Title is too long")).toBeInTheDocument();
});

test("a stop placed by typed coordinates or a map click is saved as a new place", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt("/trips/10/edit", [
    ...COMMON,
    { path: "/api/v1/trips/10", body: makeDetail() },
    { method: "POST", path: "/api/v1/trips/10/stops", status: 201, body: makeStop() },
  ]);
  await user.click(await screen.findByRole("button", { name: "Add stop" }));
  const form = screen.getByRole("form", { name: "New stop" });
  await user.click(within(form).getByRole("button", { name: "Add stop" }));
  expect(within(form).getByText("Set where the stop is.")).toBeInTheDocument();

  await user.type(within(form).getByLabelText("Place name"), "Synthetic Lake");
  await user.type(within(form).getByLabelText(/Coordinates for/), "38.1, -97.1");
  await user.click(within(form).getByRole("button", { name: "Use" }));
  expect(within(form).getByTestId("place-point")).toHaveTextContent("38.10000, -97.10000");
  // A map click replaces it.
  await user.click(within(form).getByRole("button", { name: "Pick on map" }));
  expect(screen.getByText(/Click the map to place the new stop/)).toBeInTheDocument();
  useMapStore.getState().completePick({ lon: -96.5, lat: 38.5 });
  await waitFor(() =>
    expect(within(form).getByTestId("place-point")).toHaveTextContent("38.50000, -96.50000"),
  );
  await user.selectOptions(within(form).getByLabelText("Kind"), "Lodging");
  await user.click(within(form).getByRole("button", { name: "Add stop" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/trips/10/stops")).toEqual({
      kind: "lodging",
      arrive_utc: null,
      depart_utc: null,
      tz: expect.any(String),
      notes: "",
      place: { name: "Synthetic Lake", lon: -96.5, lat: 38.5 },
    }),
  );
});

test("stop and leg notes show in the lists and are edited in their forms", async () => {
  const user = userEvent.setup();
  const trip = makeDetail({
    stops: [makeStop({ notes: "Synthetic: pool closed" })],
    legs: [makeLeg({ notes: "Synthetic: roadworks" })],
  });
  const { fetchMock } = renderAt("/trips/10/edit", [
    ...COMMON,
    { path: "/api/v1/trips/10", body: trip },
    { method: "PATCH", path: "/api/v1/stops/100", body: makeStop() },
    { method: "PATCH", path: "/api/v1/legs/200", body: makeLeg() },
  ]);
  const stops = await screen.findByRole("region", { name: "Stops" });
  expect(stops).toHaveTextContent("Synthetic: pool closed");
  const legs = screen.getByRole("region", { name: "Legs" });
  expect(legs).toHaveTextContent("Synthetic: roadworks");

  await user.click(within(stops).getByRole("button", { name: "Edit" }));
  const stopForm = screen.getByRole("form", { name: "Edit stop" });
  const stopNotes = within(stopForm).getByLabelText("Stop notes");
  expect(stopNotes).toHaveValue("Synthetic: pool closed");
  await user.clear(stopNotes);
  await user.type(stopNotes, "Synthetic: pool open");
  await user.click(within(stopForm).getByRole("button", { name: "Save stop" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "PATCH", "/api/v1/stops/100")).toMatchObject({
      notes: "Synthetic: pool open",
    }),
  );

  await waitFor(() => expect(screen.queryByRole("form", { name: "Edit stop" })).toBeNull());
  await user.click(within(legs).getByRole("button", { name: "Edit" }));
  const legForm = screen.getByRole("form", { name: "Edit leg" });
  const legNotes = within(legForm).getByLabelText("Leg notes");
  expect(legNotes).toHaveValue("Synthetic: roadworks");
  await user.clear(legNotes);
  await user.click(within(legForm).getByRole("button", { name: "Save leg" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "PATCH", "/api/v1/legs/200")).toMatchObject({ notes: "" }),
  );
});

const CITY = {
  name: "Synthville",
  admin1: "Kansas",
  admin1_code: "KS",
  country_code: "US",
  country: "United States",
  feature_code: "PPL",
  timezone: "America/Chicago",
};
const CITIES = [
  { ...CITY, id: 9000001, population: 48000, lon: -97.5, lat: 37.5 },
  {
    ...CITY,
    id: 9000006,
    name: "Synthtown",
    admin1: "Synth Canton",
    admin1_code: "01",
    country_code: "XS",
    country: "Synthetic Republic",
    population: 0,
    timezone: "Europe/Zurich",
    lon: 8.5,
    lat: 47.3,
  },
];

test("a city found by name places the stop and suggests its name and time zone", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt("/trips/10/edit", [
    ...COMMON,
    { path: "/api/v1/trips/10", body: makeDetail() },
    { path: "/api/v1/reference/places", body: CITIES },
    { method: "POST", path: "/api/v1/trips/10/stops", status: 201, body: makeStop() },
  ]);
  await user.click(await screen.findByRole("button", { name: "Add stop" }));
  const form = screen.getByRole("form", { name: "New stop" });
  await user.type(within(form).getByLabelText(/City for/), "Synth, ks");
  await user.click(
    await within(form).findByRole("button", {
      name: "Synthville, Kansas, United States · 48,000 people",
    }),
  );
  expect(requests(fetchMock)).toContain("GET /api/v1/reference/places?q=Synth%2C+ks&limit=8");
  expect(within(form).getByLabelText("Place name")).toHaveValue("Synthville, KS");
  expect(within(form).getByTestId("place-point")).toHaveTextContent("37.50000, -97.50000");
  expect(within(form).getByLabelText("Arrived time zone")).toHaveValue("America/Chicago");

  // Another city replaces a suggested name, but never one the user typed.
  await user.type(within(form).getByLabelText(/City for/), "Synth");
  await user.click(await within(form).findByRole("button", { name: /^Synthtown/ }));
  expect(within(form).getByLabelText("Place name")).toHaveValue("Synthtown, Synthetic Republic");
  expect(within(form).getByLabelText("Arrived time zone")).toHaveValue("Europe/Zurich");
  await user.clear(within(form).getByLabelText("Place name"));
  await user.type(within(form).getByLabelText("Place name"), "Synthetic cabin");
  await user.type(within(form).getByLabelText(/City for/), "Synth");
  await user.click(await within(form).findByRole("button", { name: /^Synthville/ }));
  expect(within(form).getByLabelText("Place name")).toHaveValue("Synthetic cabin");

  await user.click(within(form).getByRole("button", { name: "Add stop" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/trips/10/stops")).toEqual({
      kind: "destination",
      arrive_utc: null,
      depart_utc: null,
      tz: "America/Chicago",
      notes: "",
      place: { name: "Synthetic cabin", lon: -97.5, lat: 37.5 },
    }),
  );
});

const NEAR = (label: string) => ({
  label,
  country: { code: "US", name: "Synthetic States" },
  region: { code: "US-KS", name: "Kansas" },
  county: null,
  place: null,
});

test("a point picked without a name gets the offline suggestion, never over a typed name", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt("/trips/10/edit", [
    ...COMMON,
    { path: "/api/v1/trips/10", body: makeDetail() },
    {
      path: "/api/v1/reference/reverse",
      body: (url: string) =>
        NEAR(
          url.includes("lon=-96.5")
            ? "near Fakeburg, Kansas, United States"
            : "near Synthville, Kansas, United States",
        ),
    },
    { method: "POST", path: "/api/v1/trips/10/stops", status: 201, body: makeStop() },
  ]);
  await user.click(await screen.findByRole("button", { name: "Add stop" }));
  const form = screen.getByRole("form", { name: "New stop" });
  await user.type(within(form).getByLabelText(/Coordinates for/), "37.6, -97.41");
  await user.click(within(form).getByRole("button", { name: "Use" }));
  const name = within(form).getByLabelText("Place name");
  await waitFor(() => expect(name).toHaveValue("near Synthville, Kansas, United States"));
  expect(within(form).getByText("Suggested from the location.")).toBeInTheDocument();
  expect(requests(fetchMock)).toContain("GET /api/v1/reference/reverse?lon=-97.41&lat=37.6");

  // A map click replaces a suggested name …
  await user.click(within(form).getByRole("button", { name: "Pick on map" }));
  useMapStore.getState().completePick({ lon: -96.5, lat: 38.5 });
  await waitFor(() => expect(name).toHaveValue("near Fakeburg, Kansas, United States"));

  // … but not a typed one: that offers the suggestion as a button instead.
  await user.clear(name);
  await user.type(name, "Synthetic cabin");
  await user.type(within(form).getByLabelText(/Coordinates for/), "37.6, -97.41");
  await user.click(within(form).getByRole("button", { name: "Use" }));
  const accept = await within(form).findByRole("button", {
    name: "Use “near Synthville, Kansas, United States”",
  });
  expect(name).toHaveValue("Synthetic cabin");
  await user.click(accept);
  expect(name).toHaveValue("near Synthville, Kansas, United States");

  await user.click(within(form).getByRole("button", { name: "Add stop" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/trips/10/stops")).toMatchObject({
      place: { name: "near Synthville, Kansas, United States", lon: -97.41, lat: 37.6 },
    }),
  );
});

test("a new leg starts where the last one ended and connects stops", async () => {
  const user = userEvent.setup();
  const motel = makeStop({
    id: 101,
    place: { ...makeStop().place, id: 501, name: "Synthetic Motel" },
  });
  const trip = makeDetail({
    stops: [makeStop(), motel],
    legs: [makeLeg({ origin_stop_id: 100, destination_stop_id: 101, end_tz: "America/Denver" })],
  });
  const { fetchMock } = renderAt("/trips/10/edit", [
    ...COMMON,
    { path: "/api/v1/trips/10", body: trip },
    { method: "POST", path: "/api/v1/trips/10/legs", status: 201, body: makeLeg({ id: 201 }) },
  ]);
  await user.click(await screen.findByRole("button", { name: "Add leg" }));
  const form = screen.getByRole("form", { name: "New leg" });
  expect(within(form).getByLabelText("From stop")).toHaveValue("101");
  await user.selectOptions(within(form).getByLabelText("To stop"), "Synthetic Lake");
  await user.type(within(form).getByLabelText("Departed"), "2024-05-02T08:15");
  await user.click(within(form).getByRole("button", { name: "Add leg" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/trips/10/legs")).toMatchObject({
      mode: "drive",
      origin_stop_id: 101,
      destination_stop_id: 100,
      // Denver (the previous leg's arrival zone) is UTC-6 in May.
      start_utc: "2024-05-02T14:15:00Z",
      start_tz: "America/Denver",
      end_utc: null,
      origin_airport_id: null,
    }),
  );
});

test("moving a leg saves the whole new order", async () => {
  const user = userEvent.setup();
  const trip = makeDetail({
    legs: [
      makeLeg({ id: 200, origin_label: "A" }),
      makeLeg({ id: 201, sequence: 2, origin_label: "B" }),
    ],
  });
  const { fetchMock } = renderAt("/trips/10/edit", [
    ...COMMON,
    { path: "/api/v1/trips/10", body: trip },
    { method: "POST", path: "/api/v1/trips/10/legs/order", body: [] },
  ]);
  await user.click(await screen.findByRole("button", { name: /Move Drive B to \? up/ }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/trips/10/legs/order")).toEqual({
      leg_ids: [201, 200],
    }),
  );
  expect(screen.getByRole("button", { name: /Move Drive A to \? up/ })).toBeDisabled();
});

test("Add me first creates my traveller profile when my account has none", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt(
    "/trips/10/edit",
    [
      ...COMMON,
      { path: "/api/v1/trips/10", body: makeDetail() },
      { method: "POST", path: "/api/v1/me/person", status: 201, body: { ...ME, person_id: 77 } },
      {
        method: "POST",
        path: "/api/v1/trips/10/participants",
        status: 201,
        body: makeParticipant(77, "Synthetic Member", { is_me: true }),
      },
    ],
    { ...ME, person_id: null },
  );
  await user.click(await screen.findByRole("button", { name: "Add me" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/trips/10/participants")).toEqual({ person_id: 77 }),
  );
  const calls = requests(fetchMock);
  expect(calls.indexOf("POST /api/v1/me/person")).toBeLessThan(
    calls.indexOf("POST /api/v1/trips/10/participants"),
  );
});

test("people are added from the picker or created on the spot; removing asks the API", async () => {
  const user = userEvent.setup();
  const trip = makeDetail({ participants: [makeParticipant(8, "Synthetic Kid")] });
  const { fetchMock } = renderAt(
    "/trips/10/edit",
    [
      ...COMMON,
      { path: "/api/v1/trips/10", body: trip },
      {
        method: "POST",
        path: "/api/v1/trips/10/participants",
        status: 201,
        body: makeParticipant(7, "x"),
      },
      {
        method: "POST",
        path: "/api/v1/persons",
        status: 201,
        body: {
          id: 9,
          display_name: "Synthetic Friend",
          visibility: "family",
          is_me: false,
          has_account: false,
          can_edit: true,
        },
      },
      { method: "DELETE", path: "/api/v1/trips/10/participants/8", status: 204 },
    ],
    { ...ME, person_id: 3 },
  );
  await screen.findByRole("option", { name: "Synthetic Parent" });
  await user.selectOptions(screen.getByLabelText("Person to add"), "Synthetic Parent");
  await user.click(screen.getByRole("button", { name: /^Add$/ }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/trips/10/participants")).toEqual({ person_id: 7 }),
  );
  await user.type(screen.getByLabelText("New person's name"), "Synthetic Friend");
  await user.click(screen.getByRole("button", { name: "Add new person" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/trips/10/participants")).toEqual({ person_id: 9 }),
  );
  expect(lastBody(fetchMock, "POST", "/api/v1/persons")).toEqual({
    display_name: "Synthetic Friend",
  });
  await user.click(screen.getByRole("button", { name: "Remove Synthetic Kid" }));
  await waitFor(() =>
    expect(requests(fetchMock)).toContain("DELETE /api/v1/trips/10/participants/8"),
  );
});

test("a trip the caller can see but not edit says so", async () => {
  renderAt("/trips/10/edit", [
    ...COMMON,
    {
      path: "/api/v1/trips/10",
      body: makeDetail({
        access: { edit: false, delete: false, contribute: true, add_leg: "contribution" },
      }),
    },
  ]);
  expect(await screen.findByText("You can't edit this trip.")).toBeInTheDocument();
  expect(screen.queryByRole("form")).not.toBeInTheDocument();
});

test("a refused change shows the server's reason", async () => {
  const user = userEvent.setup();
  renderAt("/trips/10/edit", [
    ...COMMON,
    { path: "/api/v1/trips/10", body: makeDetail({ legs: [makeLeg()] }) },
    { method: "DELETE", path: "/api/v1/legs/200", status: 403, body: { detail: "not allowed" } },
  ]);
  await user.click(await screen.findByRole("button", { name: /Delete Drive/ }));
  expect(await screen.findByRole("alert")).toHaveTextContent("not allowed");
});

test("saving the trip's fields sends only what the form holds and stays in the editor", async () => {
  const user = userEvent.setup();
  const trip = makeDetail({ visibility: "family", notes: "old" });
  const { fetchMock } = renderAt("/trips/10/edit", [
    ...COMMON,
    { path: "/api/v1/trips/10", body: trip },
    { method: "PATCH", path: "/api/v1/trips/10", body: { ...trip, title: "Renamed" } },
  ]);
  const title = await screen.findByLabelText("Title");
  await user.clear(title);
  await user.type(title, "Renamed");
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText(/^Saved at /)).toBeInTheDocument();
  expect(screen.getByTestId("location")).toHaveTextContent("/trips/10/edit");
  expect(lastBody(fetchMock, "PATCH", "/api/v1/trips/10")).toEqual({
    title: "Renamed",
    start_date: "2024-05-01",
    end_date: "2024-05-03",
    purpose_id: 2,
    visibility: "family",
    notes: "old",
  });
});

test("a flight leg takes airports, an airline, a seat and a cabin", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt("/trips/10/edit", [
    ...COMMON,
    { path: "/api/v1/trips/10", body: makeDetail() },
    {
      path: "/api/v1/reference/airports",
      body: [
        {
          id: 31,
          iata_code: "SYA",
          icao_code: "KSYA",
          ident: "KSYA",
          name: "Synthetic Intl",
          municipality: "Synthville",
          iso_country: "US",
          type: "large_airport",
          lon: -97,
          lat: 38,
        },
      ],
    },
    {
      path: "/api/v1/reference/airlines",
      body: [
        { id: 9, name: "Old Synthetic Air", iata: "OS", icao: "OSY", country: "", active: false },
      ],
    },
    { method: "POST", path: "/api/v1/trips/10/legs", status: 201, body: makeLeg({ id: 201 }) },
  ]);
  await user.click(await screen.findByRole("button", { name: "Add leg" }));
  const form = screen.getByRole("form", { name: "New leg" });
  await user.selectOptions(within(form).getByLabelText("Mode"), "flight");
  await user.type(within(form).getByLabelText("From airport"), "SYA");
  await user.click(await within(form).findByRole("button", { name: /SYA Synthetic Intl/ }));
  expect(within(form).getByRole("button", { name: "Clear origin airport" })).toBeInTheDocument();
  await user.type(within(form).getByLabelText("Airline"), "old");
  await user.click(await within(form).findByRole("button", { name: /OS Old Synthetic Air/ }));
  await user.type(within(form).getByLabelText("Flight number"), "123");
  await user.type(within(form).getByLabelText("Seat"), "12A");
  await user.selectOptions(within(form).getByLabelText("Cabin"), "business");
  await user.click(within(form).getByRole("button", { name: "Add leg" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/trips/10/legs")).toMatchObject({
      mode: "flight",
      origin_airport_id: 31,
      destination_airport_id: null,
      origin_label: "SYA Synthetic Intl, Synthville",
      airline_id: 9,
      flight_number: "123",
      seat: "12A",
      cabin_class: "business",
    }),
  );
});

test("a drive leg sends no flight fields", async () => {
  const user = userEvent.setup();
  const leg = makeLeg({
    mode: "flight",
    airline_id: 9,
    airline: { id: 9, name: "Synthetic Air", code: "SY" },
    seat: "1A",
    cabin_class: "first",
  });
  const { fetchMock } = renderAt("/trips/10/edit", [
    ...COMMON,
    { path: "/api/v1/trips/10", body: makeDetail({ legs: [leg] }) },
    { method: "PATCH", path: "/api/v1/legs/200", body: leg },
  ]);
  await user.click(await screen.findByRole("button", { name: "Edit" }));
  const form = screen.getByRole("form", { name: "Edit leg" });
  expect(within(form).getByText("SY Synthetic Air")).toBeInTheDocument();
  expect(within(form).getByLabelText("Seat")).toHaveValue("1A");
  await user.selectOptions(within(form).getByLabelText("Mode"), "drive");
  await user.click(within(form).getByRole("button", { name: "Save leg" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "PATCH", "/api/v1/legs/200")).toMatchObject({
      mode: "drive",
      airline_id: null,
      seat: "",
      cabin_class: null,
    }),
  );
});

test("core editors set who was on each leg", async () => {
  const user = userEvent.setup();
  const trip = makeDetail({
    participants: [makeParticipant(7, "Synthetic Parent"), makeParticipant(8, "Synthetic Kid")],
    legs: [makeLeg({ participant_ids: [7, 8] })],
  });
  const { fetchMock } = renderAt("/trips/10/edit", [
    // Before COMMON: the first matching route answers.
    {
      path: "/api/v1/persons",
      body: [
        { id: 7, display_name: "Synthetic Parent", visibility: "family", is_me: false },
        { id: 9, display_name: "Synthetic Friend", visibility: "family", is_me: false },
      ],
    },
    ...COMMON,
    { path: "/api/v1/trips/10", body: trip },
    { method: "PUT", path: "/api/v1/legs/200/participants/8", body: makeLeg() },
    { method: "PUT", path: "/api/v1/legs/200/participants/9", body: makeLeg() },
  ]);
  await user.click(await screen.findByRole("button", { name: /^People on Drive/ }));
  const box = screen.getByRole("group", { name: "People on this leg" });
  await user.click(within(box).getByLabelText("Synthetic Kid"));
  await waitFor(() =>
    expect(lastBody(fetchMock, "PUT", "/api/v1/legs/200/participants/8")).toEqual({
      on_leg: false,
    }),
  );
  await user.selectOptions(
    await within(box).findByLabelText("Someone only on this leg"),
    "Synthetic Friend",
  );
  await user.click(within(box).getByRole("button", { name: "Add to leg" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "PUT", "/api/v1/legs/200/participants/9")).toEqual({
      on_leg: true,
    }),
  );
});
