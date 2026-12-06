/** After any change to a home period, refresh every home list and validation report (all
 * persons, all filters): one place, like trips/cache.ts. */
import { useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import {
  getListHomePeriodsQueryKey,
  getListHomeSuggestionsQueryKey,
  getValidateHomePeriodsQueryKey,
} from "../api/generated";

export function useInvalidateHomes() {
  const client = useQueryClient();
  return useCallback(
    () =>
      Promise.all(
        [
          getListHomePeriodsQueryKey(),
          getListHomeSuggestionsQueryKey(),
          getValidateHomePeriodsQueryKey(),
        ].map((queryKey) => client.invalidateQueries({ queryKey: [...queryKey] })),
      ),
    [client],
  );
}
