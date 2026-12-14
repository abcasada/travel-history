/**
 * The public trip page's interactive map (item 39, D-440): its own small entry, loaded by
 * Django's public page (`travel/public/templates/public/trip.html`) from the app's own origin,
 * outside the SPA. It reads only `/t/<slug>/map` (the snapshot's simplified, clipped and
 * trimmed lines with their mode, for line colour only) and draws them on the app's basemap.
 * The page keeps its server-drawn SVG until the map has drawn the lines, so with no script, an
 * old browser or a failed request the visitor still sees the routes. No cookies, no other
 * requests: the page's CSP allows scripts, styles and data from this origin and the basemap host.
 */
import "maplibre-gl/dist/maplibre-gl.css";
import "../map/maplibreWorker";
import type { ExpressionSpecification, LngLatBoundsLike, StyleSpecification } from "maplibre-gl";
import { Map as MapLibre, NavigationControl } from "maplibre-gl";
import { config } from "../config";
import { parsePublicBasemap, pickPublicMode } from "../map/basemap";
import { MODE_COLORS } from "../trips/labels";

type Lines = GeoJSON.FeatureCollection<GeoJSON.LineString, { mode: string }>;

const MODE_COLOR = [
  "match",
  ["get", "mode"],
  ...Object.entries(MODE_COLORS).flat(),
  MODE_COLORS.other,
] as unknown as ExpressionSpecification;

/** No basemap reachable: the lines on a plain background are still a map. */
const PLAIN_STYLE: StyleSpecification = {
  version: 8,
  sources: {},
  layers: [{ id: "background", type: "background", paint: { "background-color": "#f1f5f9" } }],
};

/** The style for this trip: the app's own basemap if the page embeds one (the server has it on
 * for visitors, D-480) and the whole trip lies inside it, else the hosted one. The self-hosted
 * style is a separate chunk, loaded only here. */
export async function chooseStyle(
  raw: string | undefined,
  bounds: LngLatBoundsLike,
  origin: string,
): Promise<string | StyleSpecification> {
  const info = parsePublicBasemap(raw);
  if (!info) return config.basemapStyle;
  const [[west = 0, south = 0] = [], [east = 0, north = 0] = []] = bounds as [
    [number, number],
    [number, number],
  ];
  if (pickPublicMode(info, [west, south, east, north]) !== "self") return config.basemapStyle;
  try {
    const { selfHostedStyle } = await import("../map/selfHostedStyle");
    return selfHostedStyle(info, origin);
  } catch {
    return config.basemapStyle;
  }
}

/** The lines' bounding box, or null when there is nothing to draw. */
export function linesBounds(data: Lines): LngLatBoundsLike | null {
  let minX = Number.POSITIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  for (const feature of data.features) {
    for (const [x = Number.NaN, y = Number.NaN] of feature.geometry.coordinates) {
      if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
      minX = Math.min(minX, x);
      minY = Math.min(minY, y);
      maxX = Math.max(maxX, x);
      maxY = Math.max(maxY, y);
    }
  }
  if (!Number.isFinite(minX)) return null;
  return [
    [minX, minY],
    [maxX, maxY],
  ];
}

function addLines(map: MapLibre, data: Lines) {
  if (map.getSource("routes")) return;
  map.addSource("routes", { type: "geojson", data });
  map.addLayer({
    id: "routes",
    type: "line",
    source: "routes",
    layout: { "line-cap": "round", "line-join": "round" },
    paint: {
      "line-color": MODE_COLOR,
      "line-width": 3.5,
      "line-dasharray": [
        "case",
        ["==", ["get", "mode"], "flight"],
        ["literal", [2, 1.5]],
        ["literal", [1]],
      ],
    },
  });
}

export async function mountPublicMap(container: HTMLElement): Promise<void> {
  const src = container.dataset.src;
  if (!src?.startsWith("/t/")) return;
  const response = await fetch(src, {
    credentials: "omit",
    headers: { Accept: "application/geo+json" },
  });
  if (!response.ok) return;
  const data = (await response.json()) as Lines;
  const bounds = linesBounds(data);
  if (!bounds) return;
  container.hidden = false;
  const map = new MapLibre({
    container,
    style: await chooseStyle(container.dataset.basemap, bounds, window.location.origin),
    bounds,
    fitBoundsOptions: { padding: 32, maxZoom: 12 },
    attributionControl: { compact: true },
    cooperativeGestures: true,
  });
  map.addControl(new NavigationControl({ showCompass: false }), "top-right");
  let fellBack = false;
  map.on("error", () => {
    // The basemap style didn't load (offline, blocked): keep the lines on a plain background.
    if (!fellBack && !map.isStyleLoaded()) {
      fellBack = true;
      map.setStyle(PLAIN_STYLE);
    }
  });
  map.on("style.load", () => {
    addLines(map, data);
    container.dataset.state = "ready";
    for (const fallback of document.querySelectorAll<HTMLElement>("[data-map-fallback]")) {
      fallback.hidden = true;
    }
  });
}

const container = document.getElementById("public-map");
if (container) {
  mountPublicMap(container).catch(() => {
    // The server-drawn SVG stays: the page never depends on this script.
    container.hidden = true;
  });
}
