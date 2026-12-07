import type { ExpressionSpecification } from "maplibre-gl";
import { useEffect, useMemo } from "react";
import { Layer, Source, useMap } from "react-map-gl/maplibre";
import { useLocation, useSearchParams } from "react-router";
import { useGetTripMap, useListCandidates } from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { legFeatures, stopFeatures, tripBounds } from "../map/geo";
import { useShellMode } from "../shells/useShellMode";
import { MODE_COLORS } from "../trips/labels";
import { listParams, readReview, reviewPath } from "./paths";
import { current } from "./queue";

const MODE_COLOR: ExpressionSpecification = [
  "match",
  ["get", "mode"],
  ...Object.entries(MODE_COLORS).flat(),
  MODE_COLORS.other,
] as unknown as ExpressionSpecification;

/**
 * The review queue's map preview (desktop shell; a phone shows the queue as a plain list): the
 * candidate under the cursor in mode colours with its stops named, its neighbours in the queue
 * (what `m` / Shift+M would merge it with) in grey, fitted when the cursor moves. Geometry comes
 * from `GET /trips/map?status=candidate` (candidates are their owner's alone, D-200); the list
 * shares the page's cached `listCandidates` request for the cursor and neighbours.
 */
export function ReviewLayers() {
  const { pathname } = useLocation();
  const { mode } = useShellMode();
  const me = useMe();
  if (pathname !== reviewPath || mode !== "desktop" || me.role === "viewer") return null;
  return <ReviewLayersInner />;
}

function ReviewLayersInner() {
  const [params] = useSearchParams();
  const state = readReview(params);
  const list = useListCandidates(listParams(state));
  const map = useGetTripMap({ status: "candidate" });
  const cur = current(list.data ?? [], state.id);
  const neighbours = cur
    ? [cur.previous_id, cur.next_id].filter((id): id is number => id !== null)
    : [];
  const shown = cur ? [cur.id, ...neighbours] : [];
  const key = shown.join(",");
  // biome-ignore lint/correctness/useExhaustiveDependencies: `key` stands for `shown`
  const legs = useMemo(
    () => legFeatures((map.data?.legs ?? []).filter((leg) => shown.includes(leg.trip_id))),
    [map.data, key],
  );
  const stops = useMemo(
    () => stopFeatures((map.data?.stops ?? []).filter((stop) => stop.trip_id === cur?.id)),
    [map.data, cur?.id],
  );
  // The map was fetched before this candidate existed (a detection run or a split added it):
  // fetch again once per candidate it lacks.
  const missing =
    cur !== null &&
    map.data !== undefined &&
    !map.data.legs.some((l) => l.trip_id === cur.id) &&
    !map.data.stops.some((st) => st.trip_id === cur.id);
  const refetch = map.refetch;
  // biome-ignore lint/correctness/useExhaustiveDependencies: once per missing candidate
  useEffect(() => {
    if (missing) void refetch();
  }, [missing, cur?.id]);
  useFitCandidate(cur?.id ?? null, map.data);
  if (!cur) return null;
  const isCurrent: ExpressionSpecification = ["==", ["get", "trip_id"], cur.id];
  return (
    <>
      <Source id="review-legs" type="geojson" data={legs}>
        <Layer
          id="review-legs"
          type="line"
          layout={{ "line-cap": "round", "line-join": "round" }}
          paint={{
            "line-color": ["case", isCurrent, MODE_COLOR, "#94a3b8"],
            "line-width": ["case", isCurrent, 4, 2.5],
            "line-opacity": ["case", isCurrent, 0.95, 0.6],
            "line-dasharray": ["case", ["get", "routed"], ["literal", [1]], ["literal", [2, 1.5]]],
          }}
        />
      </Source>
      <Source id="review-stops" type="geojson" data={stops}>
        <Layer
          id="review-stops"
          type="circle"
          paint={{
            "circle-radius": 6,
            "circle-color": "#ffffff",
            "circle-stroke-color": "#1e3a8a",
            "circle-stroke-width": 2,
          }}
        />
        <Layer
          id="review-stop-labels"
          type="symbol"
          layout={{
            "text-field": ["get", "name"],
            // A font the basemap's glyph server has (MapLibre's default isn't served there).
            "text-font": ["Noto Sans Regular"],
            "text-size": 12,
            "text-offset": [0, 1.1],
            "text-anchor": "top",
            "text-optional": true,
          }}
          paint={{ "text-color": "#1e293b", "text-halo-color": "#ffffff", "text-halo-width": 1.5 }}
        />
      </Source>
    </>
  );
}

/** Fit the map to the candidate under the cursor once its geometry is known. */
function useFitCandidate(id: number | null, data: Parameters<typeof tripBounds>[0] | undefined) {
  const { current: ref } = useMap();
  const bounds = useMemo(() => (id !== null && data ? tripBounds(data, id) : null), [id, data]);
  const key = bounds ? `${id}:${bounds.flat().join(",")}` : null;
  // biome-ignore lint/correctness/useExhaustiveDependencies: refit only when the key changes
  useEffect(() => {
    const map = ref?.getMap();
    if (!map || !bounds) return;
    map.fitBounds(bounds, { padding: 60, maxZoom: 12, duration: 600 });
  }, [key, ref]);
}
