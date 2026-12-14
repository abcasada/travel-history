import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { BaseMap } from "./BaseMap";
import type { Basemap } from "./basemap";

const state: { info: Basemap | null } = { info: null };

vi.mock("../auth/AuthGate", () => ({ useOptionalMe: () => ({ basemap: state.info }) }));

// The style the map was given, and a way to move it (the shared setup's stand-in hides both).
vi.mock("react-map-gl/maplibre", () => ({
  default: ({
    mapStyle,
    onMoveEnd,
    children,
  }: {
    mapStyle: unknown;
    onMoveEnd?: (e: { viewState: { longitude: number; latitude: number; zoom: number } }) => void;
    children?: ReactNode;
  }) => (
    <div data-testid="basemap" data-style={typeof mapStyle === "string" ? mapStyle : "self-hosted"}>
      <button
        type="button"
        onClick={() => onMoveEnd?.({ viewState: { longitude: 2.35, latitude: 48.85, zoom: 10 } })}
      >
        go to Paris
      </button>
      <button
        type="button"
        onClick={() => onMoveEnd?.({ viewState: { longitude: -97.3, latitude: 37.7, zoom: 10 } })}
      >
        go to Wichita
      </button>
      {children}
    </div>
  ),
  NavigationControl: () => null,
}));

const KANSAS = {
  name: "kansas",
  minzoom: 0,
  maxzoom: 15,
  bounds: [-102.05, 36.99, -94.59, 40],
  bytes: 1,
};
const WORLD = { name: "world", minzoom: 0, maxzoom: 6, bounds: [-180, -85, 180, 85], bytes: 1 };
const HOSTED = "https://tiles.openfreemap.org/styles/liberty";

afterEach(() => {
  state.info = null;
});

test("without a self-hosted basemap the hosted style is used and nothing else loads", () => {
  render(<BaseMap />);
  expect(screen.getByTestId("basemap")).toHaveAttribute("data-style", HOSTED);
});

test("with one, the map draws from the app's own archives and leaves them where the extract ends", async () => {
  state.info = { base: "/basemap", build: "", fallback: "hosted", region: KANSAS, world: WORLD };
  render(<BaseMap />);
  expect(await screen.findByTestId("basemap")).toHaveAttribute("data-style", "self-hosted");
  await userEvent.click(screen.getByText("go to Paris"));
  expect(screen.getByTestId("basemap")).toHaveAttribute("data-style", HOSTED);
  await userEvent.click(screen.getByText("go to Wichita"));
  expect(await screen.findByTestId("basemap")).toHaveAttribute("data-style", "self-hosted");
});

test('with the fallback "none" it never switches to the hosted style', async () => {
  state.info = { base: "/basemap", build: "", fallback: "none", region: KANSAS, world: WORLD };
  render(<BaseMap />);
  expect(await screen.findByTestId("basemap")).toHaveAttribute("data-style", "self-hosted");
  await userEvent.click(screen.getByText("go to Paris"));
  expect(screen.getByTestId("basemap")).toHaveAttribute("data-style", "self-hosted");
});
