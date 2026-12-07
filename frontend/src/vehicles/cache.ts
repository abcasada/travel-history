/**
 * After a change to a vehicle, refresh what can show it: the vehicle list and pages, trips (a
 * leg shows its vehicle's name; a merge moves legs) and the distance statistics (by vehicle).
 */
import { type QueryClient, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import {
  getGetDistanceStatsQueryKey,
  getGetVehicleQueryKey,
  getListVehiclesQueryKey,
} from "../api/generated";
import { invalidateTrip } from "../trips/cache";

export function invalidateVehicles(client: QueryClient, vehicleIds: number[] = []) {
  return Promise.all([
    client.invalidateQueries({ queryKey: getListVehiclesQueryKey() }),
    client.invalidateQueries({ queryKey: getGetDistanceStatsQueryKey() }),
    ...vehicleIds.map((id) => client.invalidateQueries({ queryKey: getGetVehicleQueryKey(id) })),
    invalidateTrip(client),
  ]);
}

export function useInvalidateVehicles() {
  const client = useQueryClient();
  return useCallback((ids?: number[]) => invalidateVehicles(client, ids), [client]);
}
