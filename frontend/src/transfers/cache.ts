/**
 * After an offer is made or answered, refresh the offer lists and whatever an accepted offer
 * changed hands on: trips (owner, access block, lists) and vehicles (managing user).
 */
import { type QueryClient, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { getGetTripQueryKey, getListTransfersQueryKey } from "../api/generated";
import { invalidateVehicles } from "../vehicles/cache";

export function invalidateTransfers(client: QueryClient, tripIds: number[] = []) {
  return Promise.all([
    client.invalidateQueries({ queryKey: getListTransfersQueryKey() }),
    // Trip lists, the map, and each trip's page (its owner and access block change).
    ...tripIds.map((id) => client.invalidateQueries({ queryKey: getGetTripQueryKey(id) })),
    invalidateVehicles(client),
  ]);
}

export function useInvalidateTransfers() {
  const client = useQueryClient();
  return useCallback((tripIds?: number[]) => invalidateTransfers(client, tripIds), [client]);
}
