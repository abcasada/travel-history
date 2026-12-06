import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import {
  type CandidateLegOut,
  type FlightCandidateOut,
  type GroupResultOut,
  getGetFlightOverviewQueryKey,
  getListFlightCandidatesQueryKey,
  useConfirmFlightCandidate,
  useGetFlightOverview,
  useGroupFlights,
  useListFlightCandidates,
  useRejectFlightCandidate,
  useSplitFlightCandidate,
} from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { invalidateTrip } from "../trips/cache";
import { paths } from "../trips/paths";
import { Button } from "../ui/form";
import { MutationError, QueryState } from "../ui/QueryState";

/** Refresh what a grouping or review action changes: the flights page and every trip view. */
function useRefresh() {
  const client = useQueryClient();
  return () =>
    Promise.all([
      client.invalidateQueries({ queryKey: getListFlightCandidatesQueryKey() }),
      client.invalidateQueries({ queryKey: getGetFlightOverviewQueryKey() }),
      invalidateTrip(client),
    ]);
}

/**
 * `/flights`: imported flights grouped into trips (milestone 3.3, D-123). The import groups by
 * itself; "Group flights" runs it again (after fixing records, or to link Timeline flying
 * segments). Candidates are private guesses until confirmed, split or rejected here; the
 * review queue (item 19) takes this list over later.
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
  const list = useListFlightCandidates();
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
        trip; the others are grouped into suggestions for you to confirm, split or reject. Only you
        see a suggestion until you confirm it.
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
      <QueryState query={list} what="suggested trips">
        {(rows) =>
          rows.length === 0 ? (
            <p className="text-sm text-slate-600">No suggestions waiting.</p>
          ) : (
            <ul className="space-y-3">
              {rows.map((candidate) => (
                <CandidateCard key={candidate.id} candidate={candidate} />
              ))}
            </ul>
          )
        }
      </QueryState>
    </div>
  );
}

function legDate(leg: CandidateLegOut): string {
  if (!leg.start_utc) return "";
  const when = new Date(leg.start_utc);
  try {
    return when.toLocaleDateString(undefined, {
      timeZone: leg.start_tz || "UTC",
      year: "numeric",
      month: "short",
      day: "numeric",
    });
  } catch {
    return when.toISOString().slice(0, 10);
  }
}

function km(meters: number | null): string {
  return meters == null ? "" : `${Math.round(meters / 1000).toLocaleString()} km`;
}

export function CandidateCard({ candidate }: { candidate: FlightCandidateOut }) {
  const refresh = useRefresh();
  const confirm = useConfirmFlightCandidate();
  const split = useSplitFlightCandidate();
  const reject = useRejectFlightCandidate();
  const busy = confirm.isPending || split.isPending || reject.isPending;
  const label = candidate.title;
  const dates =
    candidate.start_date === candidate.end_date
      ? candidate.start_date
      : `${candidate.start_date} – ${candidate.end_date}`;

  const onReject = () => {
    if (
      !window.confirm(`Reject "${label}"? Its flights stay imported but won't be suggested again.`)
    )
      return;
    reject.mutate({ tripId: candidate.id }, { onSuccess: () => refresh() });
  };

  return (
    <li className="rounded border p-3" aria-label={`Suggested trip ${label}`}>
      <div className="mb-1 flex flex-wrap items-baseline justify-between gap-2">
        <Link to={paths.trip(candidate.id)} className="font-medium text-blue-800 underline">
          {label}
        </Link>
        <span className="text-sm text-slate-600">{dates}</span>
      </div>
      <ol className="mb-2 space-y-1 text-sm">
        {candidate.legs.map((leg, index) => (
          <li key={leg.id} className="flex flex-wrap items-center gap-2">
            <span className="font-mono">
              {leg.origin_iata ?? "?"} → {leg.destination_iata ?? "?"}
            </span>
            <span className="text-slate-600">
              {[legDate(leg), leg.airline_name, leg.flight_number, km(leg.distance_m)]
                .filter(Boolean)
                .join(" · ")}
            </span>
            {leg.timeline_segments > 0 && (
              <span className="rounded bg-emerald-50 px-1 text-xs text-emerald-800">
                in Timeline
              </span>
            )}
            {index < candidate.legs.length - 1 && (
              <Button
                disabled={busy}
                aria-label={`Split after ${leg.origin_iata} → ${leg.destination_iata}`}
                onClick={() =>
                  split.mutate(
                    { tripId: candidate.id, data: { after_leg_id: leg.id } },
                    { onSuccess: () => refresh() },
                  )
                }
              >
                Split here
              </Button>
            )}
          </li>
        ))}
      </ol>
      <div className="flex flex-wrap gap-2">
        <Button
          variant="primary"
          disabled={busy}
          aria-label={`Confirm ${label}`}
          onClick={() => confirm.mutate({ tripId: candidate.id }, { onSuccess: () => refresh() })}
        >
          Confirm
        </Button>
        <Button disabled={busy} aria-label={`Reject ${label}`} onClick={onReject}>
          Reject
        </Button>
      </div>
      <MutationError error={confirm.error ?? split.error ?? reject.error} what="the suggestion" />
    </li>
  );
}
