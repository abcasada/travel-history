import type { Basemap } from "./basemap";
import { selfHostedStyle } from "./selfHostedStyle";

vi.mock("maplibre-gl", async (original) => ({
  ...(await original<typeof import("maplibre-gl")>()),
  addProtocol: vi.fn(),
}));

const KANSAS = {
  name: "kansas",
  minzoom: 0,
  maxzoom: 15,
  bounds: [-102.05, 36.99, -94.59, 40],
  bytes: 1,
};
const WORLD = { name: "world", minzoom: 0, maxzoom: 6, bounds: [-180, -85, 180, 85], bytes: 1 };
const INFO: Basemap = {
  base: "/basemap",
  build: "",
  fallback: "hosted",
  region: KANSAS,
  world: WORLD,
};
const ORIGIN = "https://travel.example.test";

/** Every string in the style, so a stray host anywhere in it shows up. */
function strings(value: unknown): string[] {
  if (typeof value === "string") return [value];
  if (Array.isArray(value)) return value.flatMap(strings);
  if (value && typeof value === "object") return Object.values(value).flatMap(strings);
  return [];
}

test("the style names no host but the app's own origin", () => {
  const style = selfHostedStyle(INFO, ORIGIN);
  const urls = strings(style).filter((s) => /^[a-z]+:\/\//.test(s) || s.startsWith("pmtiles:"));
  expect(urls.length).toBeGreaterThan(3);
  for (const url of urls) {
    expect(url.replace(/^pmtiles:\/\//, "")).toMatch(/^https:\/\/travel\.example\.test\/basemap\//);
  }
  expect(style.glyphs).toBe(`${ORIGIN}/basemap/fonts/{fontstack}/{range}.pbf`);
  expect(style.sprite).toBe(`${ORIGIN}/basemap/sprites/v4/light`);
  expect(JSON.stringify(style)).not.toMatch(/openfreemap|protomaps\.github\.io/);
});

test("each archive draws its own zoom band: the world one below 7, the region from 7", () => {
  const style = selfHostedStyle(INFO, ORIGIN);
  expect(Object.keys(style.sources).sort()).toEqual(["region", "world"]);
  const ids = style.layers.map((l) => l.id);
  expect(new Set(ids).size).toBe(ids.length);
  for (const layer of style.layers) {
    const band = layer as { source?: string; minzoom?: number; maxzoom?: number };
    if (band.source === "world") expect(band.maxzoom ?? 24).toBeLessThanOrEqual(7);
    if (band.source === "region") expect(band.minzoom ?? 0).toBeGreaterThanOrEqual(7);
  }
  expect(style.layers.some((l) => (l as { source?: string }).source === "world")).toBe(true);
  expect(style.layers.some((l) => (l as { source?: string }).source === "region")).toBe(true);
});

test("a region alone draws at every zoom", () => {
  const style = selfHostedStyle({ ...INFO, world: null }, ORIGIN);
  expect(Object.keys(style.sources)).toEqual(["region"]);
  expect(style.layers.some((l) => (l as { minzoom?: number }).minzoom === 7)).toBe(false);
});

test("labels use only fonts the app serves", () => {
  const style = selfHostedStyle(INFO, ORIGIN);
  const used = new Set(
    strings(style.layers.map((l) => (l.layout as Record<string, unknown>)?.["text-font"])).filter(
      (s) => s.startsWith("Noto Sans"),
    ),
  );
  expect(used.has("Noto Sans Regular")).toBe(true);
  const served = [
    "Noto Sans Regular",
    "Noto Sans Medium",
    "Noto Sans Italic",
    "Noto Sans Devanagari Regular v1",
  ];
  for (const font of used) expect(served).toContain(font);
});

test("the pmtiles protocol is registered once", async () => {
  vi.resetModules();
  const { addProtocol: register } = await import("maplibre-gl");
  const { selfHostedStyle: build } = await import("./selfHostedStyle");
  build(INFO, ORIGIN);
  build(INFO, ORIGIN);
  expect(vi.mocked(register)).toHaveBeenCalledTimes(1);
  expect(vi.mocked(register).mock.calls[0]?.[0]).toBe("pmtiles");
});
