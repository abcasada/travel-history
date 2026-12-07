/** The vehicle pages (item 23, D-240): list, vehicle page (owners, merge, delete, plate only for
 * the managing user), the new-vehicle form with "Is it this one?", and quick rentals. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { MeOut, VehicleDetailOut, VehicleOut } from "../api/generated";
import { ME } from "../test/fetch";
import { lastBody, renderAt, requests } from "../test/render";
import { EMPTY_MAP } from "../test/trips";

const MAP = { path: "/api/v1/trips/map", body: EMPTY_MAP };
const MEMBER = { ...ME, person_id: 3 } as MeOut;

function vehicle(over: Partial<VehicleDetailOut> = {}): VehicleDetailOut {
  return {
    id: 5,
    label: "Synthetic wagon",
    nickname: "Synthetic wagon",
    year: 2015,
    make: "Synthetic",
    model: "Wagon",
    trim: "",
    color: "blue",
    hidden: false,
    is_rental: false,
    current_owner: "Synthetic Member",
    can_edit: true,
    manages: true,
    can_delete: true,
    merged_into: null,
    ownership: [
      {
        owner_person: null,
        outside_owner_name: "Synthetic Motors",
        outside_owner_kind: "dealer",
        valid_from: null,
        valid_to: "2020-01-01",
      },
      {
        owner_person: { id: 3, display_name: "Synthetic Member" },
        outside_owner_name: "",
        outside_owner_kind: "",
        valid_from: "2020-01-01",
        valid_to: null,
      },
    ],
    plate: "SYN1234",
    plate_last4: "1234",
    vin: "",
    ...over,
  };
}

function summary(over: Partial<VehicleOut> = {}): VehicleOut {
  const { ownership, plate, plate_last4, vin, can_delete, merged_into, ...rest } = vehicle();
  return { ...rest, ...over };
}

const PERSONS = {
  path: "/api/v1/persons",
  body: [
    {
      id: 3,
      display_name: "Synthetic Member",
      visibility: "family",
      is_me: true,
      has_account: true,
      can_edit: true,
      manages: true,
    },
    {
      id: 8,
      display_name: "Synthetic Spouse",
      visibility: "family",
      is_me: false,
      has_account: true,
      can_edit: false,
      manages: false,
    },
  ],
};

test("the list shows each vehicle with its owner; rentals and hidden ones are marked", async () => {
  renderAt("/vehicles", [
    MAP,
    {
      path: "/api/v1/vehicles",
      body: [
        summary(),
        summary({ id: 6, label: "Synthetic Rentals rental", nickname: "", is_rental: true }),
        summary({ id: 7, label: "Secret car", hidden: true }),
      ],
    },
  ]);
  const list = await screen.findByRole("list", { name: "Vehicles" });
  expect(within(list).getByRole("link", { name: "Synthetic wagon" })).toHaveAttribute(
    "href",
    "/vehicles/5",
  );
  expect(within(list).getAllByText("Synthetic Member")).toHaveLength(3);
  expect(within(list).getByText("rental")).toBeInTheDocument();
  expect(within(list).getByText("hidden")).toBeInTheDocument();
});

test("a viewer gets no add buttons", async () => {
  renderAt("/vehicles", [MAP, { path: "/api/v1/vehicles", body: [] }], {
    ...ME,
    role: "viewer",
  } as MeOut);
  expect(await screen.findByText("No vehicles yet.")).toBeInTheDocument();
  expect(screen.queryByText("Add vehicle")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Add a rental" })).not.toBeInTheDocument();
});

test("a rental in one step: the company and dates, then its page", async () => {
  const user = userEvent.setup();
  const rental = vehicle({ id: 9, label: "Synthetic Rentals rental", is_rental: true });
  const { fetchMock } = renderAt("/vehicles", [
    MAP,
    { path: "/api/v1/vehicles", body: [] },
    { method: "POST", path: "/api/v1/vehicles/quick-rental", status: 201, body: rental },
    { path: "/api/v1/vehicles/9", body: rental },
  ]);
  await user.click(await screen.findByRole("button", { name: "Add a rental" }));
  const form = screen.getByRole("group", { name: "New rental" });
  await user.click(within(form).getByRole("button", { name: "Add rental" }));
  expect(within(form).getByText("Name the rental company.")).toBeInTheDocument();
  await user.type(within(form).getByLabelText("Rental company"), "Synthetic Rentals");
  await user.type(within(form).getByLabelText("Picked up"), "2024-05-01");
  await user.type(within(form).getByLabelText("Returned"), "2024-05-05");
  await user.click(within(form).getByRole("button", { name: "Add rental" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/vehicles/quick-rental")).toEqual({
      company: "Synthetic Rentals",
      make: "",
      model: "",
      valid_from: "2024-05-01",
      valid_to: "2024-05-05",
    }),
  );
  expect(await screen.findByTestId("location")).toHaveTextContent("/vehicles/9");
});

test("the vehicle page: owners in order, plate for the manager, its trips", async () => {
  renderAt("/vehicles/5", [MAP, { path: "/api/v1/vehicles/5", body: vehicle() }]);
  expect(await screen.findByRole("heading", { name: "Synthetic wagon" })).toBeInTheDocument();
  const owners = screen.getByRole("list", { name: "Ownership history" });
  expect(
    within(owners)
      .getAllByRole("listitem")
      .map((li) => li.textContent),
  ).toEqual(["Synthetic Motors (Dealer) until Jan 1, 2020", "Synthetic Member since Jan 1, 2020"]);
  expect(screen.getByText(/Plate SYN1234/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Trips in this vehicle" })).toHaveAttribute(
    "href",
    "/trips?vehicle=5",
  );
});

test("someone else's vehicle: no plate, no edit controls", async () => {
  renderAt("/vehicles/5", [
    MAP,
    {
      path: "/api/v1/vehicles/5",
      body: vehicle({
        can_edit: false,
        manages: false,
        can_delete: false,
        plate: null,
        plate_last4: null,
        vin: null,
      }),
    },
  ]);
  expect(await screen.findByRole("heading", { name: "Synthetic wagon" })).toBeInTheDocument();
  expect(screen.queryByText(/Plate/)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Change owners" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Delete" })).not.toBeInTheDocument();
  expect(screen.queryByText("Merge a duplicate")).not.toBeInTheDocument();
});

test("a vehicle you can't see, and a merged one, which opens the vehicle it became", async () => {
  renderAt("/vehicles/99", [MAP]);
  expect(await screen.findByRole("alert")).toHaveTextContent(/doesn't exist|isn't shared/);
  const merged = vehicle({ id: 4, merged_into: 5 });
  renderAt("/vehicles/4", [
    MAP,
    { path: "/api/v1/vehicles/4", body: merged },
    { path: "/api/v1/vehicles/5", body: vehicle() },
  ]);
  await waitFor(() =>
    expect(screen.getAllByTestId("location").at(-1)).toHaveTextContent("/vehicles/5"),
  );
});

test("changing owners: checks the history, warns about a handover, saves it whole", async () => {
  const user = userEvent.setup();
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  const { fetchMock } = renderAt(
    "/vehicles/5",
    [
      MAP,
      PERSONS,
      { path: "/api/v1/vehicles/5", body: vehicle() },
      { method: "PUT", path: "/api/v1/vehicles/5/ownership", body: vehicle() },
    ],
    MEMBER,
  );
  await user.click(await screen.findByRole("button", { name: "Change owners" }));
  const editor = screen.getByRole("group", { name: "Edit owners" });
  await user.type(within(editor).getByLabelText("It changed hands on"), "2022-06-01");
  await user.click(within(editor).getByRole("button", { name: "+ New owner" }));
  await user.click(within(editor).getByRole("button", { name: "Save owners" }));
  expect(within(editor).getByText("Choose who owned it.")).toBeInTheDocument();
  await user.selectOptions(await within(editor).findByLabelText("Owner 3"), "Synthetic Spouse");
  expect(within(editor).getByText(/Synthetic Spouse has an account/)).toBeInTheDocument();
  await user.click(within(editor).getByRole("button", { name: "Save owners" }));
  expect(confirm).toHaveBeenCalled();
  await waitFor(() =>
    expect(lastBody(fetchMock, "PUT", "/api/v1/vehicles/5/ownership")).toEqual({
      periods: [
        {
          owner_person_id: null,
          outside_owner_name: "Synthetic Motors",
          outside_owner_kind: "dealer",
          valid_from: null,
          valid_to: "2020-01-01",
        },
        {
          owner_person_id: 3,
          outside_owner_name: "",
          outside_owner_kind: null,
          valid_from: "2020-01-01",
          valid_to: "2022-06-01",
        },
        {
          owner_person_id: 8,
          outside_owner_name: "",
          outside_owner_kind: null,
          valid_from: "2022-06-01",
          valid_to: null,
        },
      ],
    }),
  );
});

test("merging a duplicate into this vehicle", async () => {
  const user = userEvent.setup();
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const { fetchMock } = renderAt("/vehicles/5", [
    MAP,
    { path: "/api/v1/vehicles/5", body: vehicle() },
    {
      path: "/api/v1/vehicles",
      body: [
        summary(),
        summary({ id: 6, label: "Wagon copy" }),
        summary({ id: 7, can_edit: false, label: "Not mine" }),
      ],
    },
    { method: "POST", path: "/api/v1/vehicles/merge", body: vehicle() },
  ]);
  const select = await screen.findByLabelText("Duplicate to merge");
  expect(within(select).queryByText("Not mine")).not.toBeInTheDocument();
  await user.selectOptions(select, "Wagon copy");
  await user.click(screen.getByRole("button", { name: "Merge" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/vehicles/merge")).toEqual({
      source_id: 6,
      target_id: 5,
      use_source_ownership: false,
    }),
  );
});

test("deleting asks first; a vehicle legs use is refused with the server's reason", async () => {
  const user = userEvent.setup();
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const { fetchMock } = renderAt("/vehicles/5", [
    MAP,
    { path: "/api/v1/vehicles/5", body: vehicle() },
    {
      method: "DELETE",
      path: "/api/v1/vehicles/5",
      status: 409,
      body: { detail: "this vehicle is used on legs: merge or hide it" },
    },
  ]);
  await user.click(await screen.findByRole("button", { name: "Delete" }));
  expect(await screen.findByText(/merge or hide it/)).toBeInTheDocument();
  expect(requests(fetchMock)).toContain("DELETE /api/v1/vehicles/5");
});

test("a new vehicle: 'Is it this one?' first, then created with me as its owner", async () => {
  const user = userEvent.setup();
  const created = vehicle({ id: 12 });
  const { fetchMock } = renderAt(
    "/vehicles/new",
    [
      MAP,
      PERSONS,
      {
        path: "/api/v1/vehicles/match",
        body: [{ vehicle: summary({ label: "Family wagon" }), plate_matches: true }],
      },
      { method: "POST", path: "/api/v1/vehicles", status: 201, body: created },
      { path: "/api/v1/vehicles/12", body: created },
    ],
    MEMBER,
  );
  const form = await screen.findByRole("form", { name: "New vehicle" });
  await user.click(within(form).getByRole("button", { name: "Add vehicle" }));
  expect(within(form).getByText("Give it a nickname, or a make or model.")).toBeInTheDocument();
  await user.type(within(form).getByLabelText("Make"), "Synthetic");
  await user.type(within(form).getByLabelText("Plate ends in"), "1234");
  await user.click(within(form).getByRole("button", { name: "Check" }));
  const check = within(form).getByRole("region", { name: "Is it this one?" });
  expect(await within(check).findByRole("link", { name: "Family wagon" })).toBeInTheDocument();
  expect(within(check).getByText(/its plate ends that way/)).toBeInTheDocument();
  expect(requests(fetchMock)).toContain(
    "GET /api/v1/vehicles/match?make=Synthetic&plate_last4=1234",
  );
  await waitFor(() => expect(within(form).getByLabelText("Owned by")).toHaveValue("person:3"));
  await user.type(within(form).getByLabelText("Plate"), "SYN 9999");
  await user.click(within(form).getByRole("button", { name: "Add vehicle" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/vehicles")).toEqual({
      nickname: "",
      year: null,
      make: "Synthetic",
      model: "",
      trim: "",
      color: "",
      hidden: false,
      plate: "SYN 9999",
      vin: "",
      ownership: [
        {
          owner_person_id: 3,
          outside_owner_name: "",
          outside_owner_kind: null,
          valid_from: null,
          valid_to: null,
        },
      ],
    }),
  );
  expect(await screen.findByTestId("location")).toHaveTextContent("/vehicles/12");
});

test("editing sends only what changed", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt("/vehicles/5/edit", [
    MAP,
    { path: "/api/v1/vehicles/5", body: vehicle() },
    { method: "PATCH", path: "/api/v1/vehicles/5", body: vehicle({ color: "red" }) },
  ]);
  const form = await screen.findByRole("form", { name: "Edit vehicle" });
  await user.clear(within(form).getByLabelText("Color"));
  await user.type(within(form).getByLabelText("Color"), "red");
  await user.click(within(form).getByRole("button", { name: "Save vehicle" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "PATCH", "/api/v1/vehicles/5")).toEqual({ color: "red" }),
  );
});
