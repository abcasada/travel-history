// The hourly re-check while a trip is being edited (D-131): reads are refused once it falls due,
// saves still land within the grace (D-122), and the sign-in redirect waits for the input.
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { recheckHold, resetRecheckForTests } from "../auth/recheck";
import { makeRecheckDue } from "../test/fetch";
import { lastBody, renderAt } from "../test/render";
import { EMPTY_MAP, makeDetail } from "../test/trips";

const ROUTES = [
  { path: "/api/v1/trips/map", body: EMPTY_MAP },
  { path: "/api/v1/purposes", body: [] },
  { path: "/api/v1/persons", body: [] },
  { path: "/api/v1/trips/10", body: makeDetail() },
  { method: "PATCH", path: "/api/v1/trips/10", body: makeDetail({ title: "Synthetic renamed" }) },
];

function setUp() {
  const navigate = vi.fn();
  resetRecheckForTests(navigate);
  const view = renderAt("/trips/10/edit", ROUTES);
  return { navigate, ...view };
}

test("a refetch during an edit keeps the page and the input; saving then signs in again", async () => {
  const user = userEvent.setup();
  const { navigate, fetchMock, client } = setUp();
  const title = await screen.findByLabelText("Title");
  await user.clear(title);
  await user.type(title, "Synthetic renamed");

  // Due: every query refetches (the tab regained focus), /me included, and each is refused.
  makeRecheckDue(fetchMock);
  await act(() => client.invalidateQueries());
  expect(recheckHold()).toBe("held");
  expect(navigate).not.toHaveBeenCalled();
  expect(screen.getByLabelText("Title")).toHaveValue("Synthetic renamed");
  expect(screen.queryByRole("link", { name: "Sign in" })).not.toBeInTheDocument();

  // The save lands (within the grace), and with nothing left unsaved the tab goes to sign-in.
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(navigate).toHaveBeenCalledTimes(1));
  expect(lastBody(fetchMock, "PATCH", "/api/v1/trips/10")).toMatchObject({
    title: "Synthetic renamed",
  });
  expect(navigate.mock.calls[0]?.[0]).toMatch(/^\/auth\/login\?next=/);
});

test("a place search typed into a new stop holds the redirect until the form is cancelled", async () => {
  const user = userEvent.setup();
  const { navigate, fetchMock } = setUp();
  await user.click(await screen.findByRole("button", { name: "Add stop" }));
  const form = screen.getByRole("form", { name: "New stop" });
  await user.type(within(form).getByLabelText("Place name"), "Synthetic Lake");
  makeRecheckDue(fetchMock);
  await user.type(within(form).getByLabelText(/City for/), "Synth");
  await waitFor(() => expect(recheckHold()).toBe("held"));
  expect(navigate).not.toHaveBeenCalled();
  expect(within(form).getByLabelText("Place name")).toHaveValue("Synthetic Lake");

  await user.click(within(form).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(navigate).toHaveBeenCalledTimes(1));
});

test("past the grace the save is refused, the input stays, and a save after signing in lands", async () => {
  const user = userEvent.setup();
  const { navigate, fetchMock } = setUp();
  const title = await screen.findByLabelText("Title");
  await user.clear(title);
  await user.type(title, "Synthetic renamed");

  makeRecheckDue(fetchMock, { pastGrace: true });
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText(/Your sign-in needs renewing/)).toBeInTheDocument();
  expect(recheckHold()).toBe("ended");
  expect(screen.getByLabelText("Title")).toHaveValue("Synthetic renamed");
  expect(navigate).not.toHaveBeenCalled();

  // Signed in again in another tab (same cookie): this tab's save now works, with no redirect.
  vi.stubGlobal("fetch", fetchMock);
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText(/^Saved at/)).toBeInTheDocument();
  expect(recheckHold()).toBe("none");
  await act(() => Promise.resolve());
  expect(navigate).not.toHaveBeenCalled();
});

test("without unsaved input the redirect is immediate, as before", async () => {
  const { navigate, fetchMock, client } = setUp();
  await screen.findByLabelText("Title");
  makeRecheckDue(fetchMock);
  await act(() => client.invalidateQueries());
  expect(navigate).toHaveBeenCalledTimes(1);
  expect(recheckHold()).toBe("none");
});
