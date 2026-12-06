import type { FeatureCollection, Point } from "geojson";
import type { MapLayerMouseEvent } from "maplibre-gl";
import { useEffect, useMemo, useRef } from "react";
import { Layer, Marker, Source, useMap } from "react-map-gl/maplibre";
import { useLocation, useSearchParams } from "react-router";
import { type HomePeriodOut, useListHomePeriods } from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { useMapStore } from "../map/store";
import { homePaths, selectedPerson, underHomes } from "./paths";
import { periodName } from "./periods";
import { useHomePin } from "./store";

/**
 * Home pins, only on the private `/homes` pages (item 16): never on shared or public views, and
 * only the signed-in user's own periods (never `include_shared`). The list page shows the
 * listed person's homes and suggestions; the editor shows one draggable pin, which a map click
 * also moves.
 */
export function HomeLayers() {
  const { pathname } = useLocation();
  if (!underHomes(pathname)) return null;
  if (pathname === homePaths.list) return <ListPins />;
  return <EditorPin />;
}

/** Pins of the periods with a point; suggestions hollow, long stays grey. */
export function homeFeatures(periods: HomePeriodOut[]): FeatureCollection<Point> {
  return {
    type: "FeatureCollection",
    features: periods
      .filter((p) => p.lon != null && p.lat != null)
      .map((p) => ({
        type: "Feature",
        geometry: { type: "Point", coordinates: [p.lon as number, p.lat as number] },
        properties: { id: p.id, kind: p.kind, status: p.status, name: periodName(p) },
      })),
  };
}

const OPEN = ["suggested", "confirmed"] as ("suggested" | "confirmed")[];

function ListPins() {
  const me = useMe();
  const [params] = useSearchParams();
  const person = selectedPerson(params, me.person_id);
  // The same query (and cache entry) as the list page when a person is chosen.
  const list = useListHomePeriods(
    { person: person ?? undefined, status: OPEN },
    { query: { enabled: person !== null } },
  );
  const data = useMemo(() => homeFeatures(list.data ?? []), [list.data]);
  useFitOnce(person, data);
  if (!list.data) return null;
  return (
    <Source id="home-periods" type="geojson" data={data}>
      <Layer
        id="home-periods"
        type="circle"
        paint={{
          "circle-radius": 7,
          "circle-color": [
            "case",
            ["==", ["get", "status"], "suggested"],
            "#ffffff",
            ["==", ["get", "kind"], "long_stay"],
            "#64748b",
            "#1d4ed8",
          ],
          "circle-stroke-color": [
            "case",
            ["==", ["get", "status"], "suggested"],
            "#d97706",
            "#ffffff",
          ],
          "circle-stroke-width": 2,
        }}
      />
      <Layer
        id="home-period-labels"
        type="symbol"
        layout={{
          "text-field": ["get", "name"],
          "text-font": ["Noto Sans Regular"],
          "text-size": 12,
          "text-offset": [0, 1.2],
          "text-anchor": "top",
        }}
        paint={{ "text-halo-color": "#ffffff", "text-halo-width": 1.5 }}
      />
    </Source>
  );
}

/** Fit the map to the person's pins when the person or the number of pins changes (not on
 * every refetch, so the map stays where the user moved it). */
function useFitOnce(person: number | null, data: FeatureCollection<Point>) {
  const { current: ref } = useMap();
  const fitted = useRef("");
  useEffect(() => {
    const map = ref?.getMap();
    const key = `${person}:${data.features.length}`;
    if (!map || person === null || fitted.current === key || data.features.length === 0) return;
    fitted.current = key;
    const lons = data.features.map((f) => f.geometry.coordinates[0] as number);
    const lats = data.features.map((f) => f.geometry.coordinates[1] as number);
    map.fitBounds(
      [
        [Math.min(...lons), Math.min(...lats)],
        [Math.max(...lons), Math.max(...lats)],
      ],
      { padding: 60, maxZoom: 13, duration: 0 },
    );
  }, [ref, person, data]);
}

function EditorPin() {
  const { current: ref } = useMap();
  const pin = useHomePin((s) => s.pin);
  const focus = useHomePin((s) => s.focus);
  const setPin = useHomePin((s) => s.setPin);

  // A click on the map moves the pin, unless a form is picking a point.
  useEffect(() => {
    const map = ref?.getMap();
    if (!map) return;
    const onClick = (event: MapLayerMouseEvent) => {
      if (useMapStore.getState().pick) return;
      setPin({ lon: event.lngLat.lng, lat: event.lngLat.lat });
    };
    map.on("click", onClick);
    return () => {
      map.off("click", onClick);
    };
  }, [ref, setPin]);

  // Fly to the pin when the editor opens on one or a town was picked (not after each drag).
  useEffect(() => {
    const map = ref?.getMap();
    const current = useHomePin.getState().pin;
    if (!map || focus === 0 || !current) return;
    map.flyTo({ center: [current.lon, current.lat], zoom: Math.max(map.getZoom(), 13) });
  }, [ref, focus]);

  if (!pin) return null;
  return (
    <Marker
      longitude={pin.lon}
      latitude={pin.lat}
      anchor="bottom"
      draggable
      color="#1d4ed8"
      onDragEnd={(e) => setPin({ lon: e.lngLat.lng, lat: e.lngLat.lat })}
    />
  );
}
