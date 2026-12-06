import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import {
  type GroupResultOut,
  getGetFlightOverviewQueryKey,
  getListCandidatesQueryKey,
  useGetFlightOverview,
  useGroupFlights,
} from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { reviewUrl } from "../review/paths";
import { invalidateTrip } from "../trips/cache";
import { Button } from "../ui/form";
import { MutationError, QueryState } from "../ui/QueryState";

/** Refresh what a grouping or review action changes: the flights page and every trip view. */
function useRefresh() {
  const client = useQueryClient();
  return () =>
    Promise.all([
      client.invalidateQueries({ queryKey: getListCandidatesQueryKey() }),
      client.invalidateQueries({ queryKey: getGetFlightOverviewQueryKey() }),
      invalidateTrip(client),
    ]);
}

/**
 * `/flights`: imported flights grouped into trips (milestone 3.3, D-123). The import groups by
 * itself; "Group flights" runs it again (after fixing records, or to link Timeline flying
 * segments). Its suggested trips are private guesses reviewed in the review queue (item 19,
 * `/review?source=flight_import`), with the trips found in the location history.
 */
export function FlightsPage() {
  const me = useMe();
  if (me.role === "viewer") {
    return (
      <div className="p-4">
        <h2 className="mb-1 text-lg font-semibold">Flights</h2>
        <p className="text-sm text-slate-600">Viewers don't import flights.</p>
      </div>
    );
  }
  return <FlightsPageInner />;
}

function FlightsPageInner() {
  const overview = useGetFlightOverview();
  const group = useGroupFlights();
  const refresh = useRefresh();
  const [result, setResult] = useState<GroupResultOut | null>(null);

  const runGrouping = () =>
    group.mutate(undefined, {
      onSuccess: async (data) => {
        setResult(data);
        await refresh();
      },
    });

  return (
    <div className="p-4">
      <h2 className="mb-1 text-lg font-semibold">Flights</h2>
      <p className="mb-3 text-sm text-slate-600">
        Imported flights become legs with great-circle routes. Flights sharing a trip key form a
        trip; the others are grouped into suggestions you confirm, split, merge or reject in the
        review queue. Only you see a suggestion until you confirm it.
      </p>
      <QueryState query={overview} what="flight counts">
        {(counts) => (
          <p className="mb-2 text-sm" data-testid="flight-counts">
            {counts.records} flights imported · {counts.linked} on trips · {counts.candidates}{" "}
            suggestions · {counts.pending} not grouped yet
            {counts.unmatched > 0 && ` · ${counts.unmatched} need attention`}
            {counts.dismissed > 0 && ` · ${counts.dismissed} dismissed`}
          </p>
        )}
      </QueryState>
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Button variant="primary" onClick={runGrouping} disabled={group.isPending}>
          Group flights
        </Button>
        <Link to="/imports" className="text-sm text-blue-700 underline">
          Import flights
        </Link>
        <MutationError error={group.error} what="grouping" />
      </div>
      {result && (
        <p
          className="mb-4 rounded bg-slate-50 p-2 text-sm"
          role="status"
          data-testid="group-result"
        >
          {result.legs_created} legs made, {result.matched} matched to legs you had,{" "}
          {result.candidates_created} new suggestions, {result.trips_created} trips from trip keys,{" "}
          {result.segments_linked} Timeline flights linked.
        </p>
      )}
      <h3 className="mb-2 font-medium">Suggested trips</h3>
      <QueryState query={overview} what="suggested trips">
        {(counts) =>
          counts.candidates === 0 ? (
            <p className="text-sm text-slate-600">No suggestions waiting.</p>
          ) : (
            <p className="text-sm">
              {counts.candidates === 1
                ? "1 suggested trip waits"
                : `${counts.candidates} suggested trips wait`}{" "}
              in the review queue, with the trips found in your location history.{" "}
              <Link to={reviewUrl({ source: "flight_import" })} className="text-blue-700 underline">
                Review flight suggestions
              </Link>
            </p>
          )
        }
      </QueryState>
    </div>
  );
}
