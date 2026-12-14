import { config } from "../config";
import { chooseStyle, linesBounds, mountPublicMap } from "./map";

const line = (coordinates: number[][]) => ({
  type: "Feature" as const,
  properties: { mode: "drive" },
  geometry: { type: "LineString" as const, coordinates },
});

test("the map fits every published line", () => {
  const data = {
    type: "FeatureCollection" as const,
    features: [
      line([
        [-97.2, 37.7],
        [-96.2, 37.6],
      ]),
      line([
        [-95.6, 38.5],
        [-95.0, 38.1],
      ]),
    ],
  };
  expect(linesBounds(data)).toEqual([
    [-97.2, 37.6],
    [-95.0, 38.5],
  ]);
  expect(linesBounds({ type: "FeatureCollection", features: [] })).toBeNull();
});

test("only the page's own map data is fetched", async () => {
  const fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
  const container = document.createElement("div");
  container.hidden = true;
  container.dataset.src = "https://elsewhere.example/t/x/map";
  await mountPublicMap(container);
  expect(fetchMock).not.toHaveBeenCalled();
  expect(container.hidden).toBe(true);
  vi.unstubAllGlobals();
});

test("a page with nothing to draw keeps its server-drawn map", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValue(
        new Response(JSON.stringify({ type: "FeatureCollection", features: [] }), { status: 200 }),
      ),
  );
  const container = document.createElement("div");
  container.hidden = true;
  container.dataset.src = "/t/AAAAAAAAAAAAAAAAAAAAAA/map";
  await mountPublicMap(container);
  expect(container.hidden).toBe(true);
  expect(container.dataset.state).toBeUndefined();
  vi.unstubAllGlobals();
});

describe("the public map's style", () => {
  const block = JSON.stringify({
    base: "/pm/basemap",
    build: "",
    fallback: "hosted",
    region: {
      name: "kansas",
      minzoom: 0,
      maxzoom: 15,
      bounds: [-102.05, 36.99, -94.59, 40],
      bytes: 1,
    },
    world: null,
  });
  const wichita: [[number, number], [number, number]] = [
    [-97.5, 37.5],
    [-96.5, 38.5],
  ];

  test("a page without the self-hosted basemap keeps the hosted style", async () => {
    expect(await chooseStyle(undefined, wichita, "https://x.test")).toBe(config.basemapStyle);
    expect(await chooseStyle("{broken", wichita, "https://x.test")).toBe(config.basemapStyle);
  });

  test("a trip inside the extract uses the page's own origin, one outside the hosted style", async () => {
    const own = await chooseStyle(block, wichita, "https://x.test");
    expect(typeof own).toBe("object");
    expect(JSON.stringify(own)).toContain("pmtiles://https://x.test/pm/basemap/region.pmtiles");
    expect(JSON.stringify(own)).not.toContain("openfreemap");
    const paris: [[number, number], [number, number]] = [
      [2.2, 48.8],
      [2.5, 48.9],
    ];
    expect(await chooseStyle(block, paris, "https://x.test")).toBe(config.basemapStyle);
  });
});
