/** "This looks like the same trip as …" (item 34, D-320): the duplicate check's offers on a
 * trip page, and the same rows in the review page's "Possible duplicates". Nothing is merged
 * here: each offer opens the merge page, which previews exactly what would happen. */
import { useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";
import {
  type TripDetailOut,
  type TripDuplicateOut,
  useDismissTripDuplicate,
  useGetTripDuplicates,
  useListTripDuplicates,
} from "../api/generated";
import { formatDateRange } from "../lib/time";
import { Button } from "../ui/form";
import { MutationError } from "../ui/QueryState";
import { actionLabel, invalidateDuplicates, noActionLine, whyLine } from "./duplicates";
import { paths } from "./paths";

export function DuplicateRow({
  match,
  showTrip = false,
}: {
  match: TripDuplicateOut;
  showTrip?: boolean;
}) {
  const client = useQueryClient();
  const dismiss = useDismissTripDuplicate();
  const action = actionLabel(match);
  const { trip, other } = match;
  return (
    <li
      className="rounded border border-sky-200 bg-sky-50 p-2 text-sm"
      aria-label={`Looks like ${other.title}`}
    >
      {showTrip && (
        <p>
          <Link to={paths.trip(trip.id)} className="font-medium text-blue-800 underline">
            {trip.title}
          </Link>{" "}
          <span className="text-slate-600">
            ({formatDateRange(trip.start_date, trip.end_date)})
          </span>{" "}
          looks like
        </p>
      )}
      <p>
        <Link to={paths.trip(other.id)} className="font-medium text-blue-800 underline">
          {other.title}
        </Link>{" "}
        <span className="text-slate-600">
          · {other.is_owner ? "yours" : `${other.owner.display_name}'s`} ·{" "}
          {formatDateRange(other.start_date, other.end_date)}
          {match.earlier ? " · made earlier" : ""}
        </span>
      </p>
      <p className="text-slate-600">{whyLine(match)}</p>
      <div className="mt-1 flex flex-wrap items-center gap-2">
        {action ? (
          <Link
            to={paths.merge(trip.id, other.id)}
            className="rounded-md border bg-white px-3 py-1 hover:bg-slate-100"
          >
            {action}
          </Link>
        ) : (
          <span className="text-slate-600">{noActionLine(match)}</span>
        )}
        <Button
          disabled={dismiss.isPending}
          aria-label={`Not the same trip: ${other.title}`}
          onClick={() =>
            dismiss.mutate(
              { tripId: trip.id, otherId: other.id },
              { onSuccess: () => invalidateDuplicates(client, [trip.id, other.id]) },
            )
          }
        >
          Not the same trip
        </Button>
      </div>
      <MutationError error={dismiss.error} what="the offer" />
    </li>
  );
}

/** On a trip page: shown to whoever could merge this trip or add one of theirs to it. */
export function DuplicateOffers({ trip }: { trip: TripDetailOut }) {
  const enabled = trip.status === "confirmed" && (trip.access.merge || trip.access.join);
  const offers = useGetTripDuplicates(trip.id, { query: { enabled } });
  if (!enabled || !offers.data?.length) return null;
  return (
    <section aria-label="Possible duplicates" className="mt-2">
      <p className="mb-1 text-sm font-medium">
        This looks like the same trip as {offers.data.length === 1 ? "another one" : "these"}:
      </p>
      <ul className="space-y-2">
        {offers.data.map((match) => (
          <DuplicateRow key={match.other.id} match={match} />
        ))}
      </ul>
    </section>
  );
}

/** On the review page: every trip of the caller's that looks like another one. */
export function DuplicatesSection() {
  const offers = useListTripDuplicates();
  if (!offers.data?.length)
    return <MutationError error={offers.error} what="possible duplicates" />;
  return (
    <section aria-label="Possible duplicates" className="mb-5">
      <h3 className="mb-2 font-medium">Possible duplicates ({offers.data.length})</h3>
      <ul className="space-y-2">
        {offers.data.map((match) => (
          <DuplicateRow key={`${match.trip.id}-${match.other.id}`} match={match} showTrip />
        ))}
      </ul>
    </section>
  );
}
