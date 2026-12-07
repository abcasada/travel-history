import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { ApiError } from "../api/client";
import { errorKind, errorMessage } from "../api/errors";
import {
  getGetSheetFlagReviewQueryKey,
  type SheetFieldChangeOut,
  type SheetFlagReviewOut,
  type SheetRowOut,
  useApplySheetVersion,
  useGetSheetFlagReview,
  useResolveReviewFlag,
} from "../api/generated";
import { useUnsavedInput } from "../auth/unsaved";
import { FIELD_LABELS, formatValue, rowName } from "../imports/TabCard";
import { Button } from "../ui/form";
import { MutationError, QueryState } from "../ui/QueryState";
import { flagUrl } from "./paths";
import {
  allPicks,
  applyBody,
  conflictMessage,
  count,
  neededStopNames,
  noPicks,
  offered,
  type PickKind,
  type Picks,
  picksChanged,
  toggle,
} from "./sheetApply";

type Props = { flagId: number; onDone: () => Promise<unknown> | undefined };

/**
 * "Apply the sheet version" for a trip-sheet review flag (item 43g, D-280): the re-imported
 * sheet against the trip as it is now (the server diffs again on every look), every change
 * ticked, rows the sheet no longer has offered for removal one by one (never ticked). Applying
 * none of it keeps the app's version and remembers this sheet, so importing it again asks
 * nothing.
 */
export function SheetApplyPanel({ flagId, onDone }: Props) {
  const review = useGetSheetFlagReview(flagId);
  return (
    <div className="mt-2 rounded border border-amber-300 bg-white p-2" data-testid="sheet-apply">
      <QueryState query={review} what="the sheet's changes">
        {(data) => (
          // A new look (the trip or the flag changed) starts the choices again.
          <Picker key={`${data.state}:${data.trip_updated_at}`} review={data} onDone={onDone} />
        )}
      </QueryState>
    </div>
  );
}

function Picker({ review, onDone }: { review: SheetFlagReviewOut; onDone: Props["onDone"] }) {
  const client = useQueryClient();
  const apply = useApplySheetVersion();
  const resolve = useResolveReviewFlag();
  const [start] = useState(() => allPicks(review));
  const [picks, setPicks] = useState<Picks>(start);
  const [createPeople, setCreatePeople] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  useUnsavedInput(review.state === "current" && (picksChanged(picks, start) || createPeople));

  if (review.state !== "current") {
    return (
      <div className="space-y-2 text-sm">
        <p role="status">{review.message}</p>
        <div className="flex flex-wrap gap-2">
          {review.newer_flag_id !== null && (
            <Link className="text-blue-700 underline" to={flagUrl(review.newer_flag_id)}>
              Open the newer one
            </Link>
          )}
          {review.state !== "resolved" && (
            <Button
              disabled={resolve.isPending}
              onClick={() =>
                resolve.mutate({ flagId: review.flag_id }, { onSuccess: () => void onDone() })
              }
            >
              Mark reviewed
            </Button>
          )}
        </div>
        <MutationError error={resolve.error} what="the flag" />
      </div>
    );
  }

  const diff = review.diff;
  const { changes, removals } = count(picks);
  const total = offered(review);
  const kept = (diff?.stops.kept.length ?? 0) + (diff?.legs.kept.length ?? 0);
  const set = (kind: PickKind, key: string | number, on: boolean) =>
    setPicks(toggle(picks, kind, key, on, review));

  function send(chosen: Picks) {
    const { removals: removing } = count(chosen);
    if (
      removing > 0 &&
      !window.confirm(
        `Remove ${removing === 1 ? "1 stop or leg" : `${removing} stops and legs`} from the trip? This can't be undone.`,
      )
    ) {
      return;
    }
    setNotice(null);
    apply.mutate(
      { flagId: review.flag_id, data: applyBody(review, chosen, createPeople) },
      {
        onSuccess: () => void onDone(),
        onError: async (error) => {
          const body = error instanceof ApiError ? error.body : undefined;
          setNotice(conflictMessage(body) ?? errorMessage(error, "the sheet's changes"));
          if (errorKind(error) === "conflict") {
            await client.invalidateQueries({
              queryKey: getGetSheetFlagReviewQueryKey(review.flag_id),
            });
          }
        },
      },
    );
  }

  return (
    <div className="space-y-2 text-sm">
      <p className="text-xs text-slate-600">
        Tab “{review.tab}”{review.original_name && ` of ${review.original_name}`}
        {review.imported_at && `, imported ${new Date(review.imported_at).toLocaleDateString()}`}.
        Ticked changes are taken from the sheet; the rest stays as you have it in the app.
      </p>
      {review.trip_changed && (
        <p className="rounded bg-amber-50 p-2 text-amber-900" data-testid="trip-changed">
          You changed the trip after this was flagged. The list below compares the sheet with the
          trip as it is now.
        </p>
      )}
      {total === 0 && (
        <p>The trip already has everything this sheet says{kept > 0 ? " (and more)" : ""}.</p>
      )}
      {diff && diff.trip.length > 0 && (
        <Group title="Trip">
          {diff.trip.map((change) => (
            <Tick
              key={change.field}
              checked={picks.trip_fields.has(change.field)}
              onChange={(on) => set("trip_fields", change.field, on)}
            >
              <ChangeText change={change} />
            </Tick>
          ))}
        </Group>
      )}
      {diff && diff.people_added.length > 0 && (
        <Group title="People to add">
          {diff.people_added.map((name) => (
            <Tick
              key={name}
              checked={picks.people.has(name)}
              onChange={(on) => set("people", name, on)}
            >
              {name}
            </Tick>
          ))}
        </Group>
      )}
      {diff && diff.tags_added.length > 0 && (
        <Group title="Tags to add">
          {diff.tags_added.map((name) => (
            <Tick
              key={name}
              checked={picks.tags.has(name)}
              onChange={(on) => set("tags", name, on)}
            >
              {name}
            </Tick>
          ))}
        </Group>
      )}
      {diff && (
        <>
          <Rows title="New stops" rows={diff.stops.added} kind="stops" picks={picks} set={set} />
          <Rows
            title="Changed stops"
            rows={diff.stops.changed}
            kind="stops"
            picks={picks}
            set={set}
          />
          <Rows
            title="New legs"
            rows={diff.legs.added}
            kind="legs"
            picks={picks}
            set={set}
            review={review}
          />
          <Rows
            title="Changed legs"
            rows={diff.legs.changed}
            kind="legs"
            picks={picks}
            set={set}
            review={review}
          />
          {kept > 0 && (
            <Group title="Not in the sheet: kept unless you tick them for removal">
              {diff.stops.kept.map((row) => (
                <Tick
                  key={`s${row.stop_id}`}
                  checked={row.stop_id != null && picks.remove_stops.has(row.stop_id)}
                  onChange={(on) => row.stop_id != null && set("remove_stops", row.stop_id, on)}
                >
                  Remove the stop {rowName(row)}
                </Tick>
              ))}
              {diff.legs.kept.map((row) => (
                <Tick
                  key={`l${row.leg_id}`}
                  checked={row.leg_id != null && picks.remove_legs.has(row.leg_id)}
                  onChange={(on) => row.leg_id != null && set("remove_legs", row.leg_id, on)}
                >
                  Remove the leg {rowName(row)}
                </Tick>
              ))}
            </Group>
          )}
        </>
      )}
      {review.unknown_people.length > 0 && total > 0 && (
        <Tick checked={createPeople} onChange={setCreatePeople}>
          Create these people if a ticked change needs them: {review.unknown_people.join(", ")}
          <span className="block text-xs text-slate-500">
            New people are visible to the family, like people added in the app.
          </span>
        </Tick>
      )}
      {notice && (
        <p role="alert" className="rounded bg-red-50 p-2 text-red-800">
          {notice}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {total > 1 && (
          <>
            <Button
              variant="link"
              onClick={() =>
                setPicks({
                  ...allPicks(review),
                  remove_stops: picks.remove_stops,
                  remove_legs: picks.remove_legs,
                })
              }
            >
              Tick all
            </Button>
            <Button
              variant="link"
              onClick={() =>
                setPicks({
                  ...noPicks(),
                  remove_stops: picks.remove_stops,
                  remove_legs: picks.remove_legs,
                })
              }
            >
              Untick all
            </Button>
          </>
        )}
        {(changes > 0 || removals > 0) && (
          <Button variant="primary" disabled={apply.isPending} onClick={() => send(picks)}>
            {applyLabel(changes, removals, total)}
          </Button>
        )}
        <Button disabled={apply.isPending} onClick={() => send(noPicks())}>
          {total === 0 ? "Done" : "Keep the app's version"}
        </Button>
      </div>
      {total > 0 && (
        <p className="text-xs text-slate-500">
          “Keep the app's version” changes nothing and remembers this sheet: importing it again
          won't ask again. A later, different sheet will.
        </p>
      )}
    </div>
  );
}

export function applyLabel(changes: number, removals: number, total: number): string {
  const what =
    changes === total && total > 0
      ? "Apply all changes"
      : changes > 0
        ? `Apply ${changes === 1 ? "1 change" : `${changes} changes`}`
        : "";
  const removing = removals > 0 ? `remove ${removals === 1 ? "1 row" : `${removals} rows`}` : "";
  const text = [what, removing].filter(Boolean).join(" and ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function Group({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <fieldset>
      <legend className="text-xs font-medium text-slate-700">{title}</legend>
      <div className="ml-1 space-y-0.5">{children}</div>
    </fieldset>
  );
}

function Tick({
  checked,
  onChange,
  children,
}: {
  checked: boolean;
  onChange: (on: boolean) => void;
  children: React.ReactNode;
}) {
  return (
    <label className="flex items-start gap-2">
      <input
        type="checkbox"
        className="mt-1"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
      />
      <span className="min-w-0 break-words">{children}</span>
    </label>
  );
}

function ChangeText({ change }: { change: SheetFieldChangeOut }) {
  return (
    <>
      {FIELD_LABELS[change.field] ?? change.field}: {formatValue(change.old)} →{" "}
      {formatValue(change.new)}
    </>
  );
}

function Rows({
  title,
  rows,
  kind,
  picks,
  set,
  review,
}: {
  title: string;
  rows: SheetRowOut[];
  kind: "stops" | "legs";
  picks: Picks;
  set: (kind: PickKind, key: string, on: boolean) => void;
  review?: SheetFlagReviewOut;
}) {
  const keyed = rows.filter((row) => row.sheet_key);
  if (keyed.length === 0) return null;
  return (
    <Group title={title}>
      {keyed.map((row) => {
        const key = row.sheet_key as string;
        const needs = review ? neededStopNames(review, key) : [];
        return (
          <Tick key={key} checked={picks[kind].has(key)} onChange={(on) => set(kind, key, on)}>
            {row.row !== null && row.row !== undefined && (
              <span className="mr-1 text-xs text-slate-500">row {row.row}</span>
            )}
            {rowName(row)}
            {needs.length > 0 && (
              <span className="block text-xs text-slate-500">
                Needs the new stop{needs.length > 1 ? "s" : ""} {needs.join(", ")} (ticked with it)
              </span>
            )}
            {row.changes && row.changes.length > 0 && (
              <ul className="ml-4 text-xs text-slate-600">
                {row.changes.map((change) => (
                  <li key={change.field}>
                    <ChangeText change={change} />
                  </li>
                ))}
              </ul>
            )}
          </Tick>
        );
      })}
    </Group>
  );
}
