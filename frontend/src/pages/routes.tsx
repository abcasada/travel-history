import { Route, Routes } from "react-router";
import { AccessRequestPage } from "../admin/AccessRequestPage";
import { AdminPage } from "../admin/AdminPage";
import { FlightsPage } from "../flights/FlightsPage";
import { BakeoffPage } from "../history/BakeoffPage";
import { HomeEditPage, HomeNewPage } from "../homes/HomeEditor";
import { HomesPage } from "../homes/HomesPage";
import { ImportsPage } from "../imports/ImportsPage";
import { TripSheetPreviewPage } from "../imports/TripSheetPreviewPage";
import { PeoplePage } from "../people/PeoplePage";
import { ReviewPage } from "../review/ReviewPage";
import { LegRoutePage } from "../routing/LegRoutePage";
import { StatsPage } from "../stats/StatsPage";
import { TransfersPage } from "../transfers/TransfersPage";
import { MergePage } from "../trips/MergePage";
import { PurposesPage } from "../trips/PurposesPage";
import { TagsPage } from "../trips/TagsPage";
import { TripDetailPage } from "../trips/TripDetailPage";
import { TripEditPage, TripNewPage } from "../trips/TripEditPage";
import { TripListPage } from "../trips/TripListPage";
import { VehicleEditPage, VehicleNewPage } from "../vehicles/VehicleForm";
import { VehiclePage } from "../vehicles/VehiclePage";
import { VehiclesPage } from "../vehicles/VehiclesPage";
import { AboutPage } from "./About";
import { HistoryPage } from "./History";
import { MePage } from "./Me";
import { Placeholder } from "./Placeholder";
import { TrackersPage } from "./Trackers";
import { UploadDevicesPage } from "./UploadDevices";

/** List-pane content per route; both shells render the same routes. Paths are built with
 * trips/paths.ts; the map layers read the same URL (map/MapLayers.tsx). */
export function ListRoutes() {
  return (
    <Routes>
      <Route index element={<TripListPage title="Your trips" />} />
      <Route path="trips" element={<TripListPage />} />
      <Route path="trips/new" element={<TripNewPage />} />
      <Route path="trips/:tripId" element={<TripDetailPage />} />
      <Route path="trips/:tripId/edit" element={<TripEditPage />} />
      <Route path="trips/:tripId/merge" element={<MergePage />} />
      <Route path="trips/:tripId/legs/:legId/route" element={<LegRoutePage />} />
      <Route path="tags" element={<TagsPage />} />
      <Route path="purposes" element={<PurposesPage />} />
      <Route path="people" element={<PeoplePage />} />
      <Route path="review" element={<ReviewPage />} />
      <Route path="stats" element={<StatsPage />} />
      <Route path="vehicles" element={<VehiclesPage />} />
      <Route path="vehicles/new" element={<VehicleNewPage />} />
      <Route path="vehicles/:vehicleId" element={<VehiclePage />} />
      <Route path="vehicles/:vehicleId/edit" element={<VehicleEditPage />} />
      <Route path="flights" element={<FlightsPage />} />
      <Route path="imports" element={<ImportsPage />} />
      <Route path="imports/:batchId" element={<TripSheetPreviewPage />} />
      <Route path="history" element={<HistoryPage />} />
      <Route path="history/bakeoff" element={<BakeoffPage />} />
      <Route path="homes" element={<HomesPage />} />
      <Route path="homes/new" element={<HomeNewPage />} />
      <Route path="homes/:periodId/edit" element={<HomeEditPage />} />
      <Route path="trackers" element={<TrackersPage />} />
      <Route path="devices" element={<UploadDevicesPage />} />
      <Route path="transfers" element={<TransfersPage />} />
      <Route path="about" element={<AboutPage />} />
      <Route path="me" element={<MePage />} />
      <Route path="admin" element={<AdminPage />} />
      <Route path="admin/requests/:requestId" element={<AccessRequestPage />} />
      <Route path="*" element={<Placeholder title="Not found" phase="—" />} />
    </Routes>
  );
}
