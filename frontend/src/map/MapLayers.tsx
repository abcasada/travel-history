import { HomeLayers } from "../homes/HomeLayers";
import { SheetLayers } from "../imports/SheetLayers";
import { ReviewLayers } from "../review/ReviewLayers";
import { LegRouteLayer } from "../routing/LegRouteLayer";
import { StatsLayers } from "../stats/StatsLayers";
import { HistoryLayers } from "./HistoryLayers";
import { MapPickHandler, MapViewTracker } from "./MapPick";
import { TripLayers } from "./TripLayers";

/** Everything drawn on the shared map, for both shells. Each layer decides from the URL whether
 * it shows, so adding a layer means adding it here (frontend-patterns.md, "Map layers"). */
export function MapLayers() {
  return (
    <>
      <StatsLayers />
      <HistoryLayers />
      <TripLayers />
      <ReviewLayers />
      <LegRouteLayer />
      <SheetLayers />
      <HomeLayers />
      <MapPickHandler />
      <MapViewTracker />
    </>
  );
}
