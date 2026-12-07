import "@testing-library/jest-dom/vitest";
import { configure } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, vi } from "vitest";
import { resetRecheckForTests } from "../auth/recheck";
import { resetUnsavedForTests } from "../auth/unsaved";
import { resetInstallForTests } from "../platform/install";
import { installMatchMedia, setDesktopMedia, setStandaloneMedia } from "./media";

// MapLibre needs WebGL, which jsdom lacks; tests check everything around the map.
vi.mock("react-map-gl/maplibre", () => ({
  default: ({ children }: { children?: ReactNode }) =>
    createElement("div", { "data-testid": "basemap" }, children),
  NavigationControl: () => null,
  // Sources expose their tile URLs, or how many GeoJSON features they hold, so tests can check
  // what the map would draw.
  Source: ({
    id,
    tiles,
    data,
    children,
  }: {
    id: string;
    tiles?: string[];
    data?: { features?: unknown[] };
    children?: ReactNode;
  }) =>
    createElement(
      "div",
      {
        "data-testid": `source-${id}`,
        "data-tiles": tiles?.join(" "),
        "data-features": data?.features?.length,
      },
      children,
    ),
  // Paint is exposed so tests can check highlighting expressions.
  Layer: ({ id, paint }: { id: string; paint?: unknown }) =>
    createElement("div", { "data-testid": `layer-${id}`, "data-paint": JSON.stringify(paint) }),
  Popup: () => null,
  // A draggable pin (the home editor's): its position, for tests.
  Marker: ({ longitude, latitude }: { longitude: number; latitude: number }) =>
    createElement("div", { "data-testid": "marker", "data-lon": longitude, "data-lat": latitude }),
  useMap: () => ({ current: undefined }),
}));

vi.mock("../map/maplibreWorker", () => ({}));

installMatchMedia();

// findBy/waitFor wait up to 3 s, not Testing Library's 1 s (item 43f, D-260). They return as
// soon as their condition holds, so this costs nothing when tests pass; it only stops a page's
// first render in a file (a cold chain of /me, the page's requests and a big component tree,
// ~0.9 s on an idle host) from failing when a parallel lane loads the machine. Fixed delays
// in the app are still waited for explicitly (a debounce, a poll), never covered by this.
configure({ asyncUtilTimeout: 3000 });

// jsdom has no ResizeObserver (used by react-resizable-panels).
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver ??= ResizeObserverStub as unknown as typeof ResizeObserver;

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  // jsdom can't navigate; tests that care pass their own spy.
  resetRecheckForTests(() => {});
  resetUnsavedForTests();
  setDesktopMedia(true);
  setStandaloneMedia(false);
  resetInstallForTests();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});
