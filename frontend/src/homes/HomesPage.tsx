import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import {
  getGetMeQueryKey,
  getListPersonsQueryKey,
  type HomePeriodOut,
  type ListHomePeriodsStatusItem,
  useCreateMyPerson,
  useDeleteHomePeriod,
  useDetectHomePeriods,
  useListHomePeriods,
  useListPersons,
  useUpdateHomePeriod,
  useValidateHomePeriods,
  type ValidationOut,
} from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { personLabel } from "../people/label";
import { Button, inputClass } from "../ui/form";
import { MutationError, QueryState } from "../ui/QueryState";
import { useInvalidateHomes } from "./cache";
import { homePaths, selectedPerson } from "./paths";
import {
  type Conflict,
  conflictsOf,
  evidenceLines,
  KIND_LABELS,
  type Kind,
  overlapNotes,
  periodName,
  periodRange,
  type TimelineItem,
  timeline,
} from "./periods";

const OPEN: ListHomePeriodsStatusItem[] = ["suggested", "confirmed"];
const REJECTED: ListHomePeriodsStatusItem[] = ["rejected"];
/** After "Detect again", the list refreshes every few seconds for this long (the run is queued). */
const POLL_MS = 90_000;

/** Dates of a gap, handed to the new-home editor in router state (never in the URL). */
export type GapPrefill = { from: string; to: string };

function kindLabel(kind: string): string {
  return KIND_LABELS[kind as Kind] ?? kind;
}

/**
 * `/homes` (item 16, §10): one person's homes and long stays as a timeline, with the gaps and
 * overlaps the server reports shown in place; detection's suggestions with their evidence
 * (Confirm / Edit / Reject); "Detect again"; and the way to enter homes by hand. Home locations
 * are sensitive: this page and its map pins exist only here, never on shared or public views.
 */
export function HomesPage() {
  const me = useMe();
  const [params, setParams] = useSearchParams();
  const persons = useListPersons();
  const mine = (persons.data ?? []).filter((p) => p.is_me || p.manages);
  const person = selectedPerson(params, me.person_id ?? mine[0]?.id ?? null);
  const editor = me.role !== "viewer";

  return (
    <div className="p-4">
      <h2 className="mb-1 text-lg font-semibold">Homes</h2>
      <p className="mb-3 text-sm text-slate-600">
        Where you lived, and long stays away from home. Homes are private: they never show on shared
        or public pages. Only a home with a map pin keeps public trips' routes away from it: a trip
        of someone whose home is an address only isn't published until it has a pin.
      </p>
      {mine.length > 1 && (
        <div className="mb-3 max-w-72">
          <label className="mb-0.5 block text-sm font-medium text-slate-700" htmlFor="home-person">
            Whose homes
          </label>
          <select
            id="home-person"
            className={inputClass}
            value={person ?? ""}
            onChange={(e) => setParams({ person: e.target.value }, { replace: true })}
          >
            {mine.map((p) => (
              <option key={p.id} value={p.id}>
                {personLabel(p)}
                {p.is_me ? " (me)" : ""}
              </option>
            ))}
          </select>
        </div>
      )}
      {person === null ? (
        persons.isPending ? null : (
          <StartWithMe />
        )
      ) : (
        <PersonHomes personId={person} own={person === me.person_id} editor={editor} />
      )}
    </div>
  );
}

/** An account without a person yet: homes belong to a person, so make the user's own first. */
function StartWithMe() {
  const client = useQueryClient();
  const create = useCreateMyPerson();
  return (
    <div className="space-y-2 text-sm">
      <p>Homes belong to a person. Add yourself first, then enter or detect your homes.</p>
      <Button
        variant="primary"
        disabled={create.isPending}
        onClick={() =>
          create.mutate(undefined, {
            onSuccess: () =>
              Promise.all([
                client.invalidateQueries({ queryKey: getGetMeQueryKey() }),
                client.invalidateQueries({ queryKey: getListPersonsQueryKey() }),
              ]),
          })
        }
      >
        Add me
      </Button>
      <MutationError error={create.error} what="person" />
    </div>
  );
}

function PersonHomes({
  personId,
  own,
  editor,
}: {
  personId: number;
  own: boolean;
  editor: boolean;
}) {
  const [pollUntil, setPollUntil] = useState(0);
  const list = useListHomePeriods(
    { person: personId, status: OPEN },
    { query: { refetchInterval: () => (Date.now() < pollUntil ? 5000 : false) } },
  );
  const validation = useValidateHomePeriods({ person: personId });
  const navigate = useNavigate();

  return (
    <>
      {editor && (
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <Link
            to={homePaths.create}
            state={{ person: personId }}
            className="rounded-md bg-blue-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-800"
          >
            Add a home
          </Link>
          {own && <DetectButton onQueued={() => setPollUntil(Date.now() + POLL_MS)} />}
        </div>
      )}
      <QueryState query={list} what="homes">
        {(rows) => {
          const suggestions = rows.filter((r) => r.status === "suggested");
          const confirmed = rows.filter((r) => r.status === "confirmed");
          return (
            <>
              {suggestions.length > 0 && (
                <section aria-label="Suggestions" className="mb-5">
                  <h3 className="mb-1 font-medium">Suggestions ({suggestions.length})</h3>
                  <p className="mb-2 text-sm text-slate-600">
                    Found in your location history from where you slept. Confirm the right ones;
                    editing one confirms it too.
                  </p>
                  <ul className="space-y-2">
                    {suggestions.map((s) => (
                      <SuggestionCard key={s.id} period={s} periods={rows} />
                    ))}
                  </ul>
                </section>
              )}
              <Timeline
                periods={confirmed}
                all={rows}
                validation={validation.data}
                onFillGap={(gap) =>
                  navigate(homePaths.create, { state: { person: personId, gap } })
                }
                editor={editor}
              />
              <RejectedList personId={personId} periods={rows} />
            </>
          );
        }}
      </QueryState>
    </>
  );
}

function DetectButton({ onQueued }: { onQueued: () => void }) {
  const detect = useDetectHomePeriods();
  const invalidate = useInvalidateHomes();
  const [note, setNote] = useState("");
  return (
    <>
      <Button
        disabled={detect.isPending}
        onClick={() =>
          detect.mutate(undefined, {
            onSuccess: async (result) => {
              setNote(
                result.queued
                  ? "Looking for homes in your location history. New suggestions appear here in a minute or two."
                  : "A detection run is already waiting; its suggestions appear here when it's done.",
              );
              onQueued();
              await invalidate();
            },
          })
        }
      >
        Detect again
      </Button>
      {note && (
        <p className="w-full text-sm text-slate-600" role="status">
          {note}
        </p>
      )}
      <MutationError error={detect.error} what="detection" />
    </>
  );
}

/** One suggestion: what and when, the evidence in plain words, Confirm / Edit / Reject. */
function SuggestionCard({ period, periods }: { period: HomePeriodOut; periods: HomePeriodOut[] }) {
  const navigate = useNavigate();
  const update = useUpdateHomePeriod();
  const invalidate = useInvalidateHomes();
  const name = `${kindLabel(period.kind)} ${periodRange(period)}`;
  const confirm = (overlap = false) =>
    update.mutateAsync({
      periodId: period.id,
      data: overlap ? { status: "confirmed", overlap_allowed: true } : { status: "confirmed" },
    });
  const conflicts = conflictsOf(update.error);
  return (
    <li
      aria-label={`Suggested ${name}`}
      className="rounded border border-amber-300 bg-amber-50 p-3"
    >
      <p className="font-medium">
        {kindLabel(period.kind)}: {periodRange(period)}
      </p>
      {period.near && <p className="text-sm text-slate-700">{period.near}</p>}
      <ul className="my-2 list-disc pl-5 text-sm text-slate-700">
        {evidenceLines(period.evidence).map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
      {period.editable && (
        <div className="flex flex-wrap gap-2">
          <Button
            variant="primary"
            disabled={update.isPending}
            onClick={() => void confirm().then(invalidate, () => {})}
          >
            Confirm
          </Button>
          <Button onClick={() => navigate(homePaths.edit(period.id))}>Edit</Button>
          <Button
            variant="danger"
            disabled={update.isPending}
            onClick={() =>
              update.mutate(
                { periodId: period.id, data: { status: "rejected" } },
                { onSuccess: () => invalidate() },
              )
            }
          >
            Reject
          </Button>
        </div>
      )}
      {conflicts.length > 0 ? (
        <OverlapOffer
          conflicts={conflicts}
          periods={periods}
          retry={() => confirm(true)}
          onDone={invalidate}
        />
      ) : (
        <MutationError error={update.error} what="home" />
      )}
    </li>
  );
}

/**
 * A save refused for overlapping confirmed periods (409): name them, and offer to allow the
 * overlap, which the server accepts only when both sides allow it (§10.2). The others are
 * changed first, then `retry` saves this one with the overlap allowed.
 */
export function OverlapOffer({
  conflicts,
  periods,
  retry,
  onDone,
}: {
  conflicts: Conflict[];
  periods: HomePeriodOut[];
  retry: () => Promise<unknown>;
  onDone: () => unknown;
}) {
  const update = useUpdateHomePeriod();
  const [failed, setFailed] = useState<unknown>(null);
  const byId = new Map(periods.map((p) => [p.id, p]));
  const allow = async () => {
    setFailed(null);
    try {
      for (const c of conflicts) {
        await update.mutateAsync({ periodId: c.id, data: { overlap_allowed: true } });
      }
      await retry();
      await onDone();
    } catch (error) {
      setFailed(error);
    }
  };
  return (
    <div className="mt-2 rounded border border-red-200 bg-red-50 p-2 text-sm" role="alert">
      <p>This overlaps:</p>
      <ul className="list-disc pl-5">
        {conflicts.map((c) => {
          const other = byId.get(c.id);
          return (
            <li key={c.id}>
              {other
                ? `${periodName(other)} (${periodRange(other)})`
                : periodRange({
                    valid_from: c.valid_from,
                    valid_to: c.valid_to,
                    from_precision: "day",
                    to_precision: "day",
                  })}
            </li>
          );
        })}
      </ul>
      <p className="mt-1">
        Fix the dates, or keep both if they really overlapped (two homes at once).
      </p>
      <div className="mt-1">
        <Button disabled={update.isPending} onClick={() => void allow()}>
          Allow the overlap
        </Button>
      </div>
      {failed !== null && <MutationError error={failed} what="home" />}
    </div>
  );
}

function Timeline({
  periods,
  all,
  validation,
  onFillGap,
  editor,
}: {
  periods: HomePeriodOut[];
  all: HomePeriodOut[];
  validation: ValidationOut | undefined;
  onFillGap: (gap: GapPrefill) => void;
  editor: boolean;
}) {
  const items: TimelineItem[] = timeline(periods, validation?.gaps ?? []);
  const notes = overlapNotes(validation?.overlaps ?? [], all);
  const current = new Set(validation?.current_ids ?? []);
  return (
    <section aria-label="Timeline" className="mb-5">
      <h3 className="mb-2 font-medium">Timeline</h3>
      {periods.length === 0 ? (
        <p className="text-sm text-slate-600">
          No homes yet. Add them by hand (childhood homes too), or import your Google Timeline and
          let detection suggest them.
        </p>
      ) : (
        <>
          {current.size > 1 && (
            <p className="mb-2 text-sm text-amber-800" role="note">
              {current.size} homes have no end date. Give the older ones an end.
            </p>
          )}
          <ol className="space-y-2">
            {items.map((item) =>
              item.type === "gap" ? (
                <li
                  key={`gap-${item.gap.after_id}-${item.gap.before_id}`}
                  className="rounded border border-dashed border-amber-400 px-3 py-2 text-sm text-amber-900"
                >
                  <span className="font-medium">Gap:</span> no home recorded for{" "}
                  {item.gap.days.toLocaleString()} {item.gap.days === 1 ? "day" : "days"} (
                  {periodRange({
                    valid_from: item.gap.start,
                    valid_to: item.gap.end,
                    from_precision: "day",
                    to_precision: "day",
                  })}
                  ).{" "}
                  {editor && (
                    <Button
                      variant="link"
                      onClick={() => onFillGap({ from: item.gap.start, to: item.gap.end })}
                    >
                      Add a home for this gap
                    </Button>
                  )}
                </li>
              ) : (
                <PeriodRow
                  key={item.period.id}
                  period={item.period}
                  current={current.has(item.period.id)}
                  notes={notes.get(item.period.id) ?? []}
                />
              ),
            )}
          </ol>
        </>
      )}
    </section>
  );
}

function PeriodRow({
  period,
  current,
  notes,
}: {
  period: HomePeriodOut;
  current: boolean;
  notes: string[];
}) {
  const navigate = useNavigate();
  const remove = useDeleteHomePeriod();
  const invalidate = useInvalidateHomes();
  const name = periodName(period);
  return (
    <li
      aria-label={`${kindLabel(period.kind)} ${name}`}
      className={`rounded border px-3 py-2 text-sm ${period.kind === "long_stay" ? "ml-4 border-slate-200 bg-slate-50" : ""}`}
    >
      <div className="flex flex-wrap items-baseline gap-x-2">
        <span className="font-medium">{name}</span>
        <span className="text-slate-600">{periodRange(period)}</span>
        {period.kind === "long_stay" && (
          <span className="rounded-full bg-slate-200 px-2 text-xs">Long stay</span>
        )}
        {current && <span className="rounded-full bg-green-100 px-2 text-xs">Current</span>}
        {period.overlap_allowed && (
          <span className="rounded-full bg-slate-100 px-2 text-xs">May overlap</span>
        )}
        {period.lat === null && (
          <span
            className="rounded-full bg-amber-100 px-2 text-xs"
            title="Not a privacy zone for public pages until it has a pin"
          >
            No map pin
          </span>
        )}
      </div>
      {period.near && name !== period.near && <p className="text-slate-600">{period.near}</p>}
      {notes.map((note) => (
        <p key={note} className="text-red-700">
          {note}
        </p>
      ))}
      {period.editable && (
        <div className="mt-1 flex items-center gap-3">
          {/* Buttons, not links: the mobile shell sizes buttons for touch. */}
          <Button
            variant="link"
            aria-label={`Edit ${name}`}
            onClick={() => navigate(homePaths.edit(period.id))}
          >
            Edit
          </Button>
          <Button
            variant="link"
            aria-label={`Delete ${name}`}
            disabled={remove.isPending}
            onClick={() => {
              if (!window.confirm(`Delete ${name} (${periodRange(period)})?`)) return;
              remove.mutate({ periodId: period.id }, { onSuccess: () => invalidate() });
            }}
          >
            Delete
          </Button>
        </div>
      )}
      <MutationError error={remove.error} what="home" />
    </li>
  );
}

/** Rejected suggestions, loaded only when opened: confirm one after all, or delete it (a deleted
 * suggestion may come back on the next detection run; a rejected one doesn't). */
function RejectedList({ personId, periods }: { personId: number; periods: HomePeriodOut[] }) {
  const [open, setOpen] = useState(false);
  const rejected = useListHomePeriods(
    { person: personId, status: REJECTED },
    { query: { enabled: open } },
  );
  return (
    <details onToggle={(e) => setOpen(e.currentTarget.open)} className="text-sm">
      <summary className="cursor-pointer text-slate-600">Rejected suggestions</summary>
      {open && (
        <QueryState query={rejected} what="suggestions">
          {(rows) =>
            rows.length === 0 ? (
              <p className="mt-1 text-slate-600">None.</p>
            ) : (
              <ul className="mt-2 space-y-2">
                {rows.map((r) => (
                  <RejectedRow key={r.id} period={r} periods={periods} />
                ))}
              </ul>
            )
          }
        </QueryState>
      )}
    </details>
  );
}

function RejectedRow({ period, periods }: { period: HomePeriodOut; periods: HomePeriodOut[] }) {
  const update = useUpdateHomePeriod();
  const remove = useDeleteHomePeriod();
  const invalidate = useInvalidateHomes();
  const confirm = (overlap = false) =>
    update.mutateAsync({
      periodId: period.id,
      data: overlap ? { status: "confirmed", overlap_allowed: true } : { status: "confirmed" },
    });
  const conflicts = conflictsOf(update.error);
  const label = `${kindLabel(period.kind)} ${periodRange(period)}`;
  return (
    <li aria-label={`Rejected ${label}`} className="rounded border px-3 py-2">
      <span>{label}</span>
      {period.near && <span className="text-slate-600"> · {period.near}</span>}
      {period.editable && (
        <div className="mt-1 flex gap-2">
          <Button
            disabled={update.isPending}
            onClick={() => void confirm().then(invalidate, () => {})}
          >
            Confirm after all
          </Button>
          <Button
            variant="danger"
            disabled={remove.isPending}
            onClick={() =>
              remove.mutate({ periodId: period.id }, { onSuccess: () => invalidate() })
            }
          >
            Delete
          </Button>
        </div>
      )}
      {conflicts.length > 0 ? (
        <OverlapOffer
          conflicts={conflicts}
          periods={periods}
          retry={() => confirm(true)}
          onDone={invalidate}
        />
      ) : (
        <MutationError error={update.error ?? remove.error} what="home" />
      )}
    </li>
  );
}
