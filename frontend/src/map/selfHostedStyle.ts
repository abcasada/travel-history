/**
 * The MapLibre style for the self-hosted basemap (item 46c, D-480): Protomaps' "light" flavor
 * (BSD-3-Clause, `@protomaps/basemaps`) over PMTiles archives the app serves itself, with its own
 * glyphs and sprites, so the style names no host but this origin. Two archives may be present: a
 * world one for the low zooms and a regional extract for the rest; each draws its own zoom band
 * so nothing is drawn twice. Loaded on demand (it carries the style generator and the PMTiles
 * reader), only when the server has the self-hosted basemap on.
 */
import { layers, namedFlavor } from "@protomaps/basemaps";
import type { LayerSpecification, StyleSpecification } from "maplibre-gl";
import { addProtocol } from "maplibre-gl";
import { Protocol } from "pmtiles";
import { type Basemap, splitZoom } from "./basemap";

let registered = false;

/** Teach MapLibre the `pmtiles://` URL scheme, once. Range requests go to the app's own origin
 * with the session cookie (same-origin fetches send it). */
export function registerPmtiles(): void {
  if (registered) return;
  registered = true;
  const protocol = new Protocol();
  addProtocol("pmtiles", protocol.tile);
}

function bandLayers(
  source: string,
  prefix: string,
  band: { min?: number; max?: number },
): LayerSpecification[] {
  return layers(source, namedFlavor("light"), { lang: "en" }).map((layer) => {
    const next = { ...layer, id: `${prefix}-${layer.id}` } as LayerSpecification & {
      minzoom?: number;
      maxzoom?: number;
    };
    if (band.min !== undefined) next.minzoom = Math.max(next.minzoom ?? 0, band.min);
    if (band.max !== undefined) next.maxzoom = Math.min(next.maxzoom ?? 24, band.max);
    return next;
  });
}

export function selfHostedStyle(info: Basemap, origin: string): StyleSpecification {
  registerPmtiles();
  const base = `${origin}${info.base}`;
  const split = splitZoom(info);
  const sources: StyleSpecification["sources"] = {};
  const drawn: LayerSpecification[] = [];
  if (info.world) {
    sources.world = { type: "vector", url: `pmtiles://${base}/world.pmtiles` };
    drawn.push(...bandLayers("world", "world", info.region ? { max: split } : {}));
  }
  if (info.region) {
    sources.region = { type: "vector", url: `pmtiles://${base}/region.pmtiles` };
    drawn.push(...bandLayers("region", "region", info.world ? { min: split } : {}));
  }
  return {
    version: 8,
    glyphs: `${base}/fonts/{fontstack}/{range}.pbf`,
    sprite: `${base}/sprites/v4/light`,
    sources,
    layers: drawn,
  };
}
