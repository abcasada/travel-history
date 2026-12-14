/**
 * Which basemap the map draws (item 46c, D-480; docs/basemap.md). The default is the hosted
 * OpenFreeMap style (`config.basemapStyle`). When Adam has fetched a regional PMTiles extract and
 * turned `TRAVEL_BASEMAP` on, `GET /me` carries a `basemap` block and the map draws from the
 * app's own origin instead (selfHostedStyle.ts, loaded only then), so viewports no longer go to
 * a third party. Outside the extract the map falls back to the hosted style, unless the server
 * says the fallback is "none".
 *
 * This file is only the decision, small enough for every bundle; the style builder (which pulls
 * in the Protomaps style generator and the PMTiles reader) is a separate chunk.
 */
import type { BasemapOut } from "../api/generated";

export type Basemap = BasemapOut;
export type BasemapMode = "self" | "hosted";

/** The zoom at which the regional archive takes over from the world low-zoom one (or from
 * nothing: without a world archive the region is drawn at every zoom). */
export function splitZoom(info: Basemap): number {
  return info.world ? info.world.maxzoom + 1 : 0;
}

function inside(bounds: number[], lng: number, lat: number): boolean {
  const [west = 0, south = 0, east = 0, north = 0] = bounds;
  return lng >= west && lng <= east && lat >= south && lat <= north;
}

/** True when the view is somewhere the self-hosted archives can't draw and the server allows
 * the hosted fallback: past the world layer's zoom, with the centre outside the regional
 * extract (or no regional extract at all). */
export function outsideExtract(info: Basemap, lng: number, lat: number, zoom: number): boolean {
  if (info.fallback !== "hosted") return false;
  if (zoom < splitZoom(info)) return false;
  if (!info.region) return info.world !== null;
  return !inside(info.region.bounds, lng, lat);
}

/** A public trip page's map picks once, from the trip's bounding box [west, south, east,
 * north]: the self-hosted archives if the whole box lies inside the extract (or the fallback
 * is "none"), else the hosted basemap. */
export function pickPublicMode(info: Basemap, box: [number, number, number, number]): BasemapMode {
  if (info.fallback !== "hosted") return "self";
  const [west, south, east, north] = box;
  const region = info.region;
  if (!region) return "hosted";
  const covered =
    inside(region.bounds, west, south) &&
    inside(region.bounds, east, north) &&
    inside(region.bounds, west, north) &&
    inside(region.bounds, east, south);
  return covered ? "self" : "hosted";
}

/** The basemap block a public trip page embeds (`data-basemap`), or null if absent or odd:
 * the page then keeps the hosted basemap. */
export function parsePublicBasemap(raw: string | undefined): Basemap | null {
  if (!raw) return null;
  try {
    const value = JSON.parse(raw) as Partial<Basemap>;
    if (typeof value.base !== "string" || !value.base.startsWith("/pm/basemap")) return null;
    if (!value.region && !value.world) return null;
    return {
      base: value.base,
      build: value.build ?? "",
      fallback: value.fallback === "none" ? "none" : "hosted",
      region: value.region ?? null,
      world: value.world ?? null,
    };
  } catch {
    return null;
  }
}
