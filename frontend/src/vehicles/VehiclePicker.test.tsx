/** The leg form's vehicle picker (item 23): pick a vehicle or add a rental on the spot; a leg
 * whose vehicle the editor can't see keeps it when saved. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { lastBody, renderAt } from "../test/render";
import { EMPTY_MAP, makeDetail, makeLeg } from "../test/trips";
import { initialLeg, toLegPayload } from "../trips/LegsEditor";

const VEHICLES = {
  path: "/api/v1/vehicles",
  body: [
    {
      id: 5,
      label: "Synthetic wagon",
      nickname: "Synthetic wagon",
      year: 2015,
      make: "Synthetic",
      model: "Wagon",
      trim: "",
      color: "",
      hidden: false,
      is_rental: false,
      current_owner: "Synthetic Member",
      can_edit: true,
      manages: true,
    },
  ],
};

test("a new leg takes the vehicle picked", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt("/trips/10/edit", [
    { path: "/api/v1/trips/map", body: EMPTY_MAP },
    { path: "/api/v1/trips/10", body: makeDetail() },
    VEHICLES,
    { method: "POST", path: "/api/v1/trips/10/legs", status: 201, body: makeLeg({ id: 201 }) },
  ]);
  await user.click(await screen.findByRole("button", { name: "Add leg" }));
  const form = screen.getByRole("form", { name: "New leg" });
  await user.selectOptions(
    within(form).getByLabelText("Vehicle"),
    await within(form).findByRole("option", { name: "Synthetic wagon" }),
  );
  await user.click(within(form).getByRole("button", { name: "Add leg" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/trips/10/legs")).toMatchObject({ vehicle_id: 5 }),
  );
});

test("a rental added from the leg form is picked for the leg", async () => {
  const user = userEvent.setup();
  const rental = { ...VEHICLES.body[0], id: 9, label: "Synthetic Rentals rental", is_rental: true };
  renderAt("/trips/10/edit", [
    { path: "/api/v1/trips/map", body: EMPTY_MAP },
    { path: "/api/v1/trips/10", body: makeDetail() },
    { path: "/api/v1/vehicles", body: [...VEHICLES.body, rental] },
    { method: "POST", path: "/api/v1/vehicles/quick-rental", status: 201, body: rental },
  ]);
  await user.click(await screen.findByRole("button", { name: "Add leg" }));
  const form = screen.getByRole("form", { name: "New leg" });
  await user.click(within(form).getByRole("button", { name: "+ Add a rental" }));
  await user.type(within(form).getByLabelText("Rental company"), "Synthetic Rentals");
  await user.click(within(form).getByRole("button", { name: "Add rental" }));
  await waitFor(() => expect(within(form).getByLabelText("Vehicle")).toHaveValue("9"));
});

test("flights take no vehicle", async () => {
  const user = userEvent.setup();
  renderAt("/trips/10/edit", [
    { path: "/api/v1/trips/map", body: EMPTY_MAP },
    { path: "/api/v1/trips/10", body: makeDetail() },
    VEHICLES,
  ]);
  await user.click(await screen.findByRole("button", { name: "Add leg" }));
  const form = screen.getByRole("form", { name: "New leg" });
  expect(within(form).getByLabelText("Vehicle")).toBeInTheDocument();
  await user.selectOptions(within(form).getByLabelText("Mode"), "flight");
  expect(within(form).queryByLabelText("Vehicle")).not.toBeInTheDocument();
});

test("the vehicle is sent only when it changed (a hidden one shows as none and stays)", () => {
  const trip = makeDetail();
  const hidden = initialLeg(trip, makeLeg({ vehicle: null }));
  expect(toLegPayload(hidden, hidden)).not.toHaveProperty("vehicle_id");
  const withCar = initialLeg(trip, makeLeg({ vehicle: { id: 5, label: "Synthetic wagon" } }));
  expect(withCar.vehicle_id).toBe("5");
  expect(toLegPayload({ ...withCar, vehicle_id: "" }, withCar)).toMatchObject({ vehicle_id: null });
  expect(toLegPayload({ ...hidden, vehicle_id: "5" }, hidden)).toMatchObject({ vehicle_id: 5 });
  expect(toLegPayload(initialLeg(trip))).not.toHaveProperty("vehicle_id");
});
