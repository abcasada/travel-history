/** GeoJSON for the territory choropleth (StatsLayers): pure, unit-tested without WebGL. */
import type { Feature, FeatureCollection, Geometry } from "geojson";
import type { TerritoryShapeOut } from "../api/generated";

export type ShapeProps = { code: string; name: string; trips: number };

export function shapeFeatures(
  shapes: TerritoryShapeOut[],
): FeatureCollection<Geometry, ShapeProps> {
  return {
    type: "FeatureCollection",
    features: shapes.map(
      (shape): Feature<Geometry, ShapeProps> => ({
        type: "Feature",
        id: shape.code,
        geometry: shape.geometry as unknown as Geometry,
        properties: { code: shape.code, name: shape.name, trips: shape.trips },
      }),
    ),
  };
}

/** Fill colour steps by the number of trips a territory was visited on. */
export const TRIP_STEPS: readonly [number, string][] = [
  [1, "#bfdbfe"],
  [2, "#60a5fa"],
  [5, "#2563eb"],
  [10, "#1e3a8a"],
];

/** [[west, south], [east, north]] around every outline, or null. (A territory across the
 * antimeridian, like Fiji or Russia, makes it span the globe: the map then shows the world.) */
export function shapesBounds(
  shapes: TerritoryShapeOut[],
): [[number, number], [number, number]] | null {
  let west = 180;
  let south = 90;
  let east = -180;
  let north = -90;
  const visit = (coords: unknown): void => {
    if (Array.isArray(coords) && typeof coords[0] === "number") {
      const [x, y] = coords as number[];
      if (x === undefined || y === undefined) return;
      west = Math.min(west, x);
      east = Math.max(east, x);
      south = Math.min(south, y);
      north = Math.max(north, y);
    } else if (Array.isArray(coords)) {
      for (const c of coords) visit(c);
    }
  };
  for (const shape of shapes) {
    visit((shape.geometry as { coordinates?: unknown }).coordinates);
  }
  if (west > east) return null;
  return [
    [west, south],
    [east, north],
  ];
}
