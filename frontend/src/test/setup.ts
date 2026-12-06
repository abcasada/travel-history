import "@testing-library/jest-dom/vitest";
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
