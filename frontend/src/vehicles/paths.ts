/** URL builders for the vehicle pages (item 23, D-240). */
import { matchPath } from "react-router";

export const vehiclePaths = {
  list: "/vehicles",
  create: "/vehicles/new",
  vehicle: (vehicleId: number) => `/vehicles/${vehicleId}`,
  edit: (vehicleId: number) => `/vehicles/${vehicleId}/edit`,
  /** The trip list filtered to trips with a leg in this vehicle. */
  trips: (vehicleId: number) => `/trips?vehicle=${vehicleId}`,
};

/** The vehicle a URL is about, else null. */
export function selectedVehicleId(pathname: string): number | null {
  const match = matchPath("/vehicles/:vehicleId/*", pathname);
  const id = Number(match?.params.vehicleId);
  return Number.isInteger(id) && id > 0 ? id : null;
}
