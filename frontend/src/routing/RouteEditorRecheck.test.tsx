// The drag editor's unsaved line holds the hourly re-check redirect (D-131).
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { recheckHold, resetRecheckForTests } from "../auth/recheck";
import { makeRecheckDue } from "../test/fetch";
import { preloadRouteEditor } from "../test/lazy";
import { renderAt } from "../test/render";
import { EMPTY_MAP, makeDetail, makeLeg, makeStop } from "../test/trips";
import { useEditorStore } from "./editor/editorStore";

// Some tests open the lazily loaded drag editor.
preloadRouteEditor();

const START = makeStop({
  id: 101,
  place: { id: 501, name: "Synthville", address: "", lon: -97.33, lat: 37.69, country_code: "" },
});
const END = makeStop({
  id: 102,
  place: { id: 502, name: "Fakeburg", address: "", lon: -97.61, lat: 38.84, country_code: "" },
});
const ROUTES = [
  { path: "/api/v1/trips/map", body: EMPTY_MAP },
  { path: "/api/v1/trips/10", body: makeDetail({ stops: [START, END] }) },
  {
    path: "/api/v1/legs/200",
    body: makeLeg({ origin_stop_id: 101, destination_stop_id: 102, current_route_id: 9 }),
  },
  { path: "/api/v1/legs/200/routes", body: [] },
  {
    path: "/api/v1/routes/9",
    body: {
      id: 9,
      engine: "valhalla",
      attribution: "Route: Valhalla",
      waypoints: [
        { lon: -97.33, lat: 37.69, role: "start" },
        { lon: -97.61, lat: 38.84, role: "end" },
      ],
      geometry: {
        type: "MultiLineString",
        coordinates: [
          [
            [-97.33, 37.69],
            [-97.61, 38.84],
          ],
        ],
      },
    },
  },
];

async function openEditor() {
  const navigate = vi.fn();
  resetRecheckForTests(navigate);
  const user = userEvent.setup();
  const view = renderAt("/trips/10/legs/200/route", ROUTES);
  await user.click(await screen.findByRole("button", { name: "Reshape on the map" }));
  expect(await screen.findByTestId("editor-status")).toHaveTextContent("2 points");
  return { navigate, user, ...view };
}

test("an unsaved line keeps the editor through a refused refetch; discarding it signs in", async () => {
  const { navigate, user, fetchMock, client } = await openEditor();
  act(() => useEditorStore.getState().insert([-97.45, 38.2]));
  expect(screen.getByTestId("editor-status")).toHaveTextContent("3 points");

  makeRecheckDue(fetchMock);
  await act(() => client.invalidateQueries());
  expect(recheckHold()).toBe("held");
  expect(navigate).not.toHaveBeenCalled();
  expect(screen.getByTestId("editor-status")).toHaveTextContent("3 points");

  await user.click(screen.getByRole("button", { name: "Discard changes" }));
  await waitFor(() => expect(navigate).toHaveBeenCalledTimes(1));
});

test("an editor opened but not changed holds nothing", async () => {
  const { navigate, fetchMock, client } = await openEditor();
  makeRecheckDue(fetchMock);
  await act(() => client.invalidateQueries());
  expect(navigate).toHaveBeenCalledTimes(1);
});
