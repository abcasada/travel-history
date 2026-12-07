import type { ExpressionSpecification } from "maplibre-gl";
import { useEffect, useMemo } from "react";
import { Layer, Source, useMap } from "react-map-gl/maplibre";
import { useLocation, useSearchParams } from "react-router";
import { type AirportStatOut, useGetFlightStats, useGetTerritoryShapes } from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { distanceParams, readStatsFilter, statsParams, statsPath } from "./filter";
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
 * from `GET /stats/territories/shapes`. Above it, the airports the person flew from or to
 * (`GET /stats/flights`, the page's flights section), larger the more often.
 */
export function StatsLayers() {
  const { pathname } = useLocation();
  if (pathname !== statsPath) return null;
  return (
    <>
      <StatsLayersInner />
      <AirportsLayer />
    </>
  );
}

export function airportFeatures(airports: AirportStatOut[]): GeoJSON.FeatureCollection {
  return {
    type: "FeatureCollection",
    features: airports.map((a) => ({
      type: "Feature",
      geometry: { type: "Point", coordinates: [a.lon, a.lat] },
      properties: { code: a.code, visits: a.visits },
    })),
  };
}

function AirportsLayer() {
  const me = useMe();
  const [params] = useSearchParams();
  const filter = readStatsFilter(params);
  const flights = useGetFlightStats(distanceParams(filter), {
    query: { enabled: filter.person !== null || me.person_id !== null },
  });
  const data = useMemo(() => airportFeatures(flights.data?.airports ?? []), [flights.data]);
  if (!flights.data || flights.data.airports.length === 0) return null;
  return (
    <Source id="stats-airports" type="geojson" data={data}>
      <Layer
        id="stats-airports-circles"
        type="circle"
        paint={{
          "circle-radius": ["interpolate", ["linear"], ["get", "visits"], 1, 4, 20, 10],
          "circle-color": "#7c3aed",
          "circle-stroke-color": "#ffffff",
          "circle-stroke-width": 1.5,
        }}
      />
      <Layer
        id="stats-airports-labels"
        type="symbol"
        minzoom={4}
        layout={{
          "text-field": ["get", "code"],
          // A font the basemap's glyph server has (MapLibre's default isn't served there).
          "text-font": ["Noto Sans Regular"],
          "text-size": 11,
          "text-offset": [0, 1.2],
        }}
        paint={{ "text-color": "#4c1d95", "text-halo-color": "#ffffff", "text-halo-width": 1 }}
      />
    </Source>
  );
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
