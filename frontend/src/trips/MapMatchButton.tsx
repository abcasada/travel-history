import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import {
  getGetLegMapMatchQueryKey,
  getListLegRoutesQueryKey,
  type LegOut,
  type MapMatchOut,
  useGetLegMapMatch,
  useMatchLegToRoads,
} from "../api/generated";
import { Button } from "../ui/form";
import { MutationError } from "../ui/QueryState";
import { useInvalidateTrip } from "./cache";

/** Legs matched with Valhalla's car costing (routing.md §13.3, D-270). */
export const MATCH_MODES = new Set(["drive", "bus"]);
const POLL_MS = 4000;

const REASONS: Record<string, string> = {
  no_points: "too few location points in the leg's time",
  outside_coverage: "it's outside the road data",
  no_match: "no road matched the points",
  unavailable: "road matching is unavailable; it will be tried again tonight",
  superseded: "the route changed meanwhile",
  not_eligible: "the leg can no longer be matched",
};

export function matchStatusText(latest: MapMatchOut): string {
  if (latest.status === "queued") return "Matching to roads…";
  if (latest.status === "matched") {
    const gaps = Number(latest.stats.gaps ?? 0);
    return gaps > 0
      ? `Matched to roads; ${gaps} ${gaps === 1 ? "gap" : "gaps"} kept as straight GPS lines`
      : "Matched to roads";
  }
  return `Couldn't match to roads: ${REASONS[latest.reason] ?? latest.reason}`;
}

/** "Match to roads" on a drive or bus leg: queues matching the leg's location history to roads
 * (a new map-matched route version; the earlier versions stay). Shown only to the person whose
 * history covers the leg (the server says so in `can_request`), with their latest attempt. */
export function MapMatchButton({
  leg,
  tripId,
  name,
}: {
  leg: LegOut;
  tripId: number;
  name: string;
}) {
  const eligible = MATCH_MODES.has(leg.mode);
  const state = useGetLegMapMatch(leg.id, {
    query: {
      enabled: eligible,
      retry: false,
      refetchInterval: (query) => (query.state.data?.latest?.status === "queued" ? POLL_MS : false),
    },
  });
  const match = useMatchLegToRoads();
  const queryClient = useQueryClient();
  const invalidateTrip = useInvalidateTrip();
  const latest = state.data?.latest ?? null;

  // When a queued match finishes with a new version, the trip's map and route list change.
  const previous = useRef(latest?.status);
  useEffect(() => {
    if (previous.current === "queued" && latest?.status === "matched") {
      invalidateTrip(tripId);
      queryClient.invalidateQueries({ queryKey: getListLegRoutesQueryKey(leg.id) });
    }
    previous.current = latest?.status;
  }, [latest?.status, invalidateTrip, queryClient, tripId, leg.id]);

  if (!eligible || !state.data) return null;
  const { can_request, gps_line_from_other } = state.data;
  if (!can_request && !latest) return null;
  const queued = latest?.status === "queued";
  const matched = latest?.status === "matched" && latest.route_id === leg.current_route_id;
  return (
    <div className="mt-1 flex flex-wrap items-baseline gap-2 text-xs">
      {latest && (
        <span className="text-slate-600" role="status">
          {matchStatusText(latest)}
        </span>
      )}
      {can_request && !queued && !matched && gps_line_from_other && (
        <span className="text-slate-600">
          This line came from someone else's location history, so it isn't matched
          to roads automatically; Match to roads uses yours.
        </span>
      )}
      {can_request && !queued && !matched && (
        <Button
          variant="link"
          aria-label={`Match ${name} to roads`}
          disabled={match.isPending}
          onClick={() =>
            match.mutate(
              { legId: leg.id },
              {
                onSuccess: (data) =>
                  queryClient.setQueryData(getGetLegMapMatchQueryKey(leg.id), data),
              },
            )
          }
        >
          Match to roads
        </Button>
      )}
      <MutationError error={match.error} what="road match" />
    </div>
  );
}
