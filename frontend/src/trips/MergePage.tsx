/** `/trips/:tripId/merge` (item 34, T35, D-320): merge this trip with another of its owner's,
 * or add one's own trip to someone else's ("join existing trip"). Pick the other trip (the
 * duplicate check's offers first, or by title), see exactly what will move, stay behind and
 * who will see what, then confirm. The server decides what's allowed and refuses a preview
 * that no longer holds (409). */
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { errorKind } from "../api/errors";
import {
  getPreviewTripMergeQueryKey,
  type MergePreviewOut,
  type TripOut,
  useGetTrip,
  useGetTripDuplicates,
  useJoinTrip,
  useListTrips,
  useMergeTrips,
  usePreviewTripMerge,
} from "../api/generated";
import { formatDateRange, formatInZone } from "../lib/time";
import { Button, inputClass } from "../ui/form";
import { MutationError, QueryState } from "../ui/QueryState";
import { defaultSurvivor, forgetMerged, invalidateSurvivor, whyLine } from "./duplicates";
import { label, MODE_LABELS, VISIBILITY_LABELS } from "./labels";
import { paths } from "./paths";
import { useTripId } from "./TripDetailPage";

type Merged = { survivorId: number; otherId: number };

export function MergePage() {
  const tripId = useTripId();
  const [params] = useSearchParams();
  const withId = Number(params.get("with"));
  const [merged, setMerged] = useState<Merged | null>(null);
  if (tripId === 0) return <p className="p-4 text-sm text-red-700">This trip doesn't exist.</p>;
  // Unmount the preview (it still reads the merged-away trip) before touching the cache.
  if (merged) return <AfterMerge {...merged} />;
  return (
    <div className="p-4">
      <Link to={paths.trip(tripId)} className="text-sm text-blue-700 hover:underline">
        ← Back to the trip
      </Link>
      <h2 className="mt-2 mb-3 text-lg font-semibold">Merge or add to another trip</h2>
      {Number.isInteger(withId) && withId > 0 && withId !== tripId ? (
        <Pair tripId={tripId} otherId={withId} onMerged={setMerged} />
      ) : (
        <PickOther tripId={tripId} />
      )}
    </div>
  );
}

/** Once merged: the merged-away trip's cached queries are dropped (nothing on screen reads them
 * any more, so nothing asks for a trip that no longer exists), then the survivor's page. */
function AfterMerge({ survivorId, otherId }: Merged) {
  const client = useQueryClient();
  const navigate = useNavigate();
  useEffect(() => {
    forgetMerged(client, otherId);
    navigate(paths.trip(survivorId), { replace: true });
    void invalidateSurvivor(client, survivorId);
  }, [client, navigate, survivorId, otherId]);
  return (
    <p className="p-4 text-sm" role="status">
      Merged.
    </p>
  );
}

/** The other trip: the duplicate check's offers, or any trip found by its title. */
function PickOther({ tripId }: { tripId: number }) {
  const [, setParams] = useSearchParams();
  const [q, setQ] = useState("");
  const offers = useGetTripDuplicates(tripId);
  const found = useListTrips({ q, limit: 20 }, { query: { enabled: q.trim().length >= 2 } });
  const pick = (id: number) => setParams({ with: String(id) });
  return (
    <>
      {offers.data && offers.data.length > 0 && (
        <section aria-label="Looks like the same trip" className="mb-4">
          <h3 className="mb-1 text-sm font-medium">Looks like the same trip</h3>
          <ul className="space-y-1 text-sm">
            {offers.data.map((match) => (
              <li key={match.other.id} className="flex flex-wrap items-baseline gap-2">
                <Button onClick={() => pick(match.other.id)}>Pick</Button>
                <span className="font-medium">{match.other.title}</span>
                <span className="text-slate-600">
                  {formatDateRange(match.other.start_date, match.other.end_date)} · {whyLine(match)}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
      <label className="block text-sm">
        <span className="mb-1 block font-medium">Find a trip by its title</span>
        <input
          className={inputClass}
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="At least two letters"
        />
      </label>
      {found.data && (
        <ul className="mt-2 space-y-1 text-sm" aria-label="Trips found">
          {found.data.items
            .filter((t) => t.id !== tripId)
            .map((t) => (
              <li key={t.id} className="flex flex-wrap items-baseline gap-2">
                <Button onClick={() => pick(t.id)}>Pick</Button>
                <span className="font-medium">{t.title}</span>
                <span className="text-slate-600">
                  {formatDateRange(t.start_date, t.end_date)}
                  {!t.is_owner && ` · ${t.owner.display_name}'s`}
                </span>
              </li>
            ))}
        </ul>
      )}
    </>
  );
}

function Pair({
  tripId,
  otherId,
  onMerged,
}: {
  tripId: number;
  otherId: number;
  onMerged: (merged: Merged) => void;
}) {
  const first = useGetTrip(tripId);
  const second = useGetTrip(otherId);
  return (
    <QueryState query={first} what="trip">
      {(a) => (
        <QueryState query={second} what="other trip">
          {(b) => <Preview a={a} b={b} onMerged={onMerged} />}
        </QueryState>
      )}
    </QueryState>
  );
}

function Preview({
  a,
  b,
  onMerged,
}: {
  a: TripOut;
  b: TripOut;
  onMerged: (merged: Merged) => void;
}) {
  const [params, setParams] = useSearchParams();
  const swapped = params.get("keep") === "other";
  const [keep, drop] = defaultSurvivor(a, b);
  const [survivor, other] = swapped ? [drop, keep] : [keep, drop];
  const query = { survivor_id: survivor.id, other_id: other.id };
  const preview = usePreviewTripMerge(query);
  const swap = () => {
    const next = new URLSearchParams(params);
    if (swapped) next.delete("keep");
    else next.set("keep", "other");
    setParams(next);
  };
  return (
    <QueryState query={preview} what="merge preview">
      {(body) => (
        <PreviewBody body={body} onSwap={body.can_swap ? swap : undefined} onMerged={onMerged} />
      )}
    </QueryState>
  );
}

function names(list: { display_name: string }[]): string {
  return list.map((p) => p.display_name).join(", ");
}

function PreviewBody({
  body,
  onSwap,
  onMerged,
}: {
  body: MergePreviewOut;
  onSwap?: () => void;
  onMerged: (merged: Merged) => void;
}) {
  const client = useQueryClient();
  const merge = useMergeTrips();
  const join = useJoinTrip();
  const mutation = body.kind === "merge" ? merge : join;
  const { survivor, other, result } = body;
  const isJoin = body.kind === "join";
  const done = () => onMerged({ survivorId: survivor.id, otherId: other.id });
  const onError = (error: unknown) => {
    if (errorKind(error) === "conflict") {
      void client.invalidateQueries({
        queryKey: getPreviewTripMergeQueryKey({ survivor_id: survivor.id, other_id: other.id }),
      });
    }
  };
  const confirm = () => {
    if (isJoin) {
      join.mutate(
        { tripId: survivor.id, data: { from_trip_id: other.id, seen: body.seen } },
        { onSuccess: done, onError },
      );
    } else {
      merge.mutate(
        { data: { survivor_id: survivor.id, other_id: other.id, seen: body.seen } },
        { onSuccess: done, onError },
      );
    }
  };
  const legsByAuthor = body.legs.length;
  return (
    <section aria-label="What will happen" className="space-y-3 text-sm">
      <p>
        {isJoin ? "Add " : "Merge "}
        <strong>{other.title}</strong> ({formatDateRange(other.start_date, other.end_date)})
        {isJoin ? ` to ${survivor.owner.display_name}'s trip ` : " into "}
        <strong>{survivor.title}</strong> ({formatDateRange(survivor.start_date, survivor.end_date)}
        ).{" "}
        {isJoin
          ? "Your trip is then deleted; what you add stays yours."
          : `"${other.title}" is then deleted.`}
      </p>
      {onSwap && <Button onClick={onSwap}>Keep “{other.title}” instead</Button>}
      {!body.allowed && (
        <p className="rounded bg-amber-50 p-2 text-amber-900" role="alert">
          {body.refusal}
        </p>
      )}
      <div>
        <h3 className="font-medium">Afterwards</h3>
        <p>
          {result.title} · {formatDateRange(result.start_date, result.end_date)} ·{" "}
          {label(VISIBILITY_LABELS, result.visibility)}
          {result.visibility !== survivor.visibility &&
            ` (was ${label(VISIBILITY_LABELS, survivor.visibility)}: the narrower of the two)`}
        </p>
      </div>
      <div>
        <h3 className="font-medium">What moves</h3>
        <ul className="list-disc pl-5">
          <li>
            {legsByAuthor} {legsByAuthor === 1 ? "leg" : "legs"} with their saved routes (unchanged)
            {isJoin && ", as your own legs"}
            {body.legs.length > 0 && (
              <ul className="list-[circle] pl-5">
                {body.legs.map((leg) => (
                  <li key={leg.id}>
                    {label(MODE_LABELS, leg.mode)} {leg.label}
                    {leg.start_utc && ` · ${formatInZone(leg.start_utc, "UTC")}`} ·{" "}
                    {leg.author.display_name}
                    {leg.becomes === "contribution" ? "'s own leg" : ""}
                  </li>
                ))}
              </ul>
            )}
          </li>
          {!isJoin && <li>{body.stops_moved} stops</li>}
          <li>
            {body.notes} notes, {body.photos} photos, {body.tracks} GPS tracks
            {body.trip_notes === "appended" && "; its notes are added to this trip's notes"}
            {body.trip_notes === "note" && "; your trip's notes become a note of yours"}
          </li>
          {body.tags.length > 0 && (
            <li>Tags: {body.tags.map((t) => `${t.name} (${t.author.display_name})`).join(", ")}</li>
          )}
          {body.tags_already_there > 0 && <li>{body.tags_already_there} tags it has already</li>}
          {body.people_added.length > 0 && <li>Added to who went: {names(body.people_added)}</li>}
          {body.review_flags > 0 && (
            <li>
              {body.review_flags} review {body.review_flags === 1 ? "flag" : "flags"}{" "}
              {body.review_flags_fate === "moved" ? "move with it" : "are dropped with your trip"}
            </li>
          )}
          {body.sheet_links > 0 && (
            <li>
              {body.sheet_links_fate === "moved"
                ? "Its spreadsheet tab now updates this trip (changes only flag it for review)"
                : "Its spreadsheet tab is skipped from now on, like a trip deleted in the app"}
            </li>
          )}
        </ul>
      </div>
      {(body.stops_left_behind.length > 0 ||
        body.people_not_carried.length > 0 ||
        body.leg_people_dropped.length > 0) && (
        <div>
          <h3 className="font-medium">What stays behind</h3>
          <ul className="list-disc pl-5">
            {body.stops_left_behind.length > 0 && (
              <li>
                Stops (the itinerary is {survivor.owner.display_name}'s):{" "}
                {body.stops_left_behind.map((s) => s.name).join(", ")}. Your legs keep the place
                names.
              </li>
            )}
            {body.people_not_carried.length > 0 && (
              <li>
                Not on {survivor.owner.display_name}'s trip, so not added:{" "}
                {names(body.people_not_carried)}. Ask {survivor.owner.display_name} to add them.
              </li>
            )}
            {body.leg_people_dropped.map((row) => (
              <li key={row.leg_id}>Taken off a leg (not on this trip): {names(row.people)}</li>
            ))}
          </ul>
        </div>
      )}
      {(body.audience.other_gains.length > 0 ||
        body.audience.survivor_gains.length > 0 ||
        body.audience.survivor_loses.length > 0 ||
        body.audience.other_loses.length > 0) && (
        <div>
          <h3 className="font-medium">Who sees it</h3>
          <ul className="list-disc pl-5">
            {body.audience.other_gains.length > 0 && (
              <li>
                Will see “{other.title}”'s content for the first time:{" "}
                {names(body.audience.other_gains)}
              </li>
            )}
            {body.audience.survivor_gains.length > 0 && (
              <li>
                Will see “{survivor.title}” for the first time:{" "}
                {names(body.audience.survivor_gains)}
              </li>
            )}
            {body.audience.survivor_loses.length > 0 && (
              <li>
                No longer sees “{survivor.title}”: {names(body.audience.survivor_loses)}
              </li>
            )}
            {body.audience.other_loses.length > 0 && (
              <li>
                No longer sees “{other.title}”'s content: {names(body.audience.other_loses)}
              </li>
            )}
          </ul>
        </div>
      )}
      {body.frozen_authors.length > 0 && (
        <p>
          {names(body.frozen_authors)} won't be on the trip, so what they added stays as it is and
          only {survivor.owner.display_name} may delete it.
        </p>
      )}
      {body.duplicate_legs.length > 0 && (
        <p>
          {body.duplicate_legs.length === 1
            ? "One leg looks"
            : `${body.duplicate_legs.length} legs look`}{" "}
          like a leg the trip has already. Both are kept: delete the one you don't want afterwards.
        </p>
      )}
      {body.allowed && (
        <Button variant="primary" onClick={confirm} disabled={mutation.isPending}>
          {isJoin ? "Add my trip" : "Merge"}
        </Button>
      )}
      {errorKind(mutation.error) === "conflict" && mutation.error ? (
        <p className="text-red-700" role="alert">
          The trips changed since this preview. Look again before confirming.
        </p>
      ) : (
        <MutationError error={mutation.error} what="the merge" />
      )}
    </section>
  );
}
