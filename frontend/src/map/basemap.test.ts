import type { Basemap } from "./basemap";
import { outsideExtract, parsePublicBasemap, pickPublicMode, splitZoom } from "./basemap";

const KANSAS = {
  name: "kansas",
  minzoom: 0,
  maxzoom: 15,
  bounds: [-102.05, 36.99, -94.59, 40],
  bytes: 1,
};
const WORLD = { name: "world", minzoom: 0, maxzoom: 6, bounds: [-180, -85, 180, 85], bytes: 1 };

function info(over: Partial<Basemap> = {}): Basemap {
  return {
    base: "/basemap",
    build: "20261214",
    fallback: "hosted",
    region: KANSAS,
    world: WORLD,
    ...over,
  };
}

test("the regional archive takes over one zoom above the world archive's last", () => {
  expect(splitZoom(info())).toBe(7);
  expect(splitZoom(info({ world: null }))).toBe(0);
});

test("below the split the world archive draws everywhere, so nothing is outside", () => {
  expect(outsideExtract(info(), 2.35, 48.85, 3.4)).toBe(false); // Paris at the initial view's zoom
  expect(outsideExtract(info(), 2.35, 48.85, 6.9)).toBe(false);
});

test("at and above the split, a centre outside the extract falls back to the hosted style", () => {
  expect(outsideExtract(info(), 2.35, 48.85, 7)).toBe(true);
  expect(outsideExtract(info(), -97.3, 37.7, 12)).toBe(false); // Wichita
  expect(outsideExtract(info(), -97.3, 41.5, 12)).toBe(true); // just north of the box
});

test("without a regional archive there is nothing to draw past the world archive's zoom", () => {
  expect(outsideExtract(info({ region: null }), -97.3, 37.7, 8)).toBe(true);
  expect(outsideExtract(info({ region: null }), -97.3, 37.7, 4)).toBe(false);
});

test("a region alone is drawn at every zoom, inside its box", () => {
  const regionOnly = info({ world: null });
  expect(outsideExtract(regionOnly, -97.3, 37.7, 1)).toBe(false);
  expect(outsideExtract(regionOnly, 2.35, 48.85, 1)).toBe(true);
});

test('"none" never asks the hosted style', () => {
  const sealed = info({ fallback: "none" });
  expect(outsideExtract(sealed, 2.35, 48.85, 12)).toBe(false);
  expect(pickPublicMode(sealed, [2.3, 48.8, 2.4, 48.9])).toBe("self");
});

test("a public trip uses the self-hosted basemap only when all of it lies inside the extract", () => {
  expect(pickPublicMode(info(), [-97.5, 37.5, -96.5, 38.5])).toBe("self");
  expect(pickPublicMode(info(), [-97.5, 37.5, -90, 38.5])).toBe("hosted"); // runs past the east edge
  expect(pickPublicMode(info({ region: null }), [-97.5, 37.5, -96.5, 38.5])).toBe("hosted");
});

test("a public page's embedded block is validated before it is believed", () => {
  const good = JSON.stringify({ ...info(), enabled: true, base: "/pm/basemap" });
  expect(parsePublicBasemap(good)?.base).toBe("/pm/basemap");
  expect(parsePublicBasemap(undefined)).toBeNull();
  expect(parsePublicBasemap("{not json")).toBeNull();
  expect(
    parsePublicBasemap(JSON.stringify({ ...info(), base: "https://elsewhere.example" })),
  ).toBeNull();
  expect(parsePublicBasemap(JSON.stringify({ ...info(), region: null, world: null }))).toBeNull();
  expect(
    parsePublicBasemap(JSON.stringify({ ...info(), base: "/pm/basemap", fallback: "weird" }))
      ?.fallback,
  ).toBe("hosted");
});
