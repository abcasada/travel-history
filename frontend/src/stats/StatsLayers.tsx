import type { ExpressionSpecification } from "maplibre-gl";
import { useEffect, useMemo } from "react";
import { Layer, Source, useMap } from "react-map-gl/maplibre";
import { useLocation, useSearchParams } from "react-router";
import { useGetTerritoryShapes } from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { readStatsFilter, statsParams, statsPath } from "./filter";
import { shapeFeatures, shapesBounds, TRIP_STEPS } from "./geo";

const FILL: ExpressionSpecification = [
  "step",
  ["get", "trips"],
  TRIP_STEPS[0]?.[1] ?? "#bfdbfe",
  ...TRIP_STEPS.slice(1).flat(),
] as unknown as ExpressionSpecification;

/**
 * The statistics page's choropleth (`/stats`): the visited territories of the chosen level,
 * darker the more trips went there. Same filter as the page (the URL), simplified outlines
 * from `GET /stats/territories/shapes`.
 */
export function StatsLayers() {
  const { pathname } = useLocation();
  if (pathname !== statsPath) return null;
  return <StatsLayersInner />;
}

function StatsLayersInner() {
  const me = useMe();
  const [params] = useSearchParams();
  const filter = readStatsFilter(params);
  const shapes = useGetTerritoryShapes(
    { ...statsParams(filter), level: filter.level },
    { query: { enabled: filter.person !== null || me.person_id !== null } },
  );
  const data = useMemo(() => shapeFeatures(shapes.data ?? []), [shapes.data]);
  const bounds = useMemo(() => shapesBounds(shapes.data ?? []), [shapes.data]);
  useFit(bounds);
  if (!shapes.data) return null;
  return (
    <Source id="stats-territories" type="geojson" data={data}>
      <Layer
        id="stats-territories-fill"
        type="fill"
        paint={{ "fill-color": FILL, "fill-opacity": 0.55 }}
      />
      <Layer
        id="stats-territories-outline"
        type="line"
        paint={{ "line-color": "#1e3a8a", "line-width": 0.8, "line-opacity": 0.7 }}
      />
    </Source>
  );
}

/** Fit the map to the visited territories when the set changes. */
function useFit(bounds: ReturnType<typeof shapesBounds>) {
  const { current: ref } = useMap();
  const key = bounds ? bounds.flat().join(",") : null;
  // biome-ignore lint/correctness/useExhaustiveDependencies: refit only when the box changes
  useEffect(() => {
    const map = ref?.getMap();
    if (!map || !bounds) return;
    map.fitBounds(bounds, { padding: 40, maxZoom: 8, duration: 600 });
  }, [key, ref]);
}
