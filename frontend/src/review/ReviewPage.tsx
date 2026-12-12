import { keepPreviousData, type QueryClient, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import {
  type CandidateOut,
  type FlagOut,
  getGetFlightOverviewQueryKey,
  getListCandidatesQueryKey,
  getListReviewFlagsQueryKey,
  useAttachCandidate,
  useConfirmCandidate,
  useDetectTrips,
  useListCandidates,
  useListHomePeriods,
  useListPurposes,
  useListReviewFlags,
  useMergeCandidates,
  useRejectCandidate,
  useResolveReviewFlag,
  useSplitCandidate,
} from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { homePaths } from "../homes/paths";
import { formatDateRange, formatInZone } from "../lib/time";
import { isTypingTarget, useShortcuts } from "../platform/shortcuts";
import { useShellMode } from "../shells/useShellMode";
import { useDistanceUnit } from "../stats/units";
import { BulkBar, type BulkPanel, useBulkChange } from "../trips/BulkBar";
import { purposeKeys } from "../trips/bulk";
import { invalidateTrip } from "../trips/cache";
import { DuplicatesSection } from "../trips/DuplicateOffers";
import { paths } from "../trips/paths";
import { Button } from "../ui/form";
import { MutationError, QueryState } from "../ui/QueryState";
import { DetectionSettings } from "./DetectionSettings";
import { evidenceLines, flagLines, isSheetFlag, legLine } from "./evidence";
import {
  listParams,
  openFlags,
  readReview,
  reviewUrl,
  SOURCE_LABELS,
  withCandidate,
} from "./paths";
import {
  afterRemoval,
  current,
  type Direction,
  mergePair,
  orderedLegs,
  splitPoints,
  splitRefusal,
  step,
} from "./queue";
import { SheetApplyPanel } from "./SheetApply";

/** What a review action changes: the queue, the flags, the flights page's counts and every
 * trip view (an accepted candidate becomes an ordinary trip). */
function refreshReview(client: QueryClient, tripId?: number) {
  return Promise.all([
    client.invalidateQueries({ queryKey: getListCandidatesQueryKey() }),
    client.invalidateQueries({ queryKey: getListReviewFlagsQueryKey() }),
    client.invalidateQueries({ queryKey: getGetFlightOverviewQueryKey() }),
    invalidateTrip(client, tripId),
  ]);
}

/**
 * `/review`: the review queue (trip-detection.md §11 "Review queue", ui.md §18.4, item 19).
 * Every kind of candidate (found in the history, grouped from flights, merged) with its
 * evidence, the one under the cursor previewed on the map (`ReviewLayers`); accept, reject,
 * merge with a neighbour, split after a leg, then tag or set the purpose of what was accepted.
 * The same page is the mobile shell's simple list (History tab): every key is also a button.
 * Above the queue, confirmed trips whose source changed (rule 7) wait to be marked reviewed.
 */
export function ReviewPage() {
  const me = useMe();
  if (me.role === "viewer") {
    return (
      <div className="p-4">
        <h2 className="mb-1 text-lg font-semibold">Review</h2>
        <p className="text-sm text-slate-600">
          Viewers have no location history or imports, so there is nothing to review.
        </p>
      </div>
    );
  }
  return <ReviewInner />;
}

function ReviewInner() {
  const [params] = useSearchParams();
  const state = readReview(params);
  const [pollUntil, setPollUntil] = useState(0);
  const list = useListCandidates(listParams(state), {
    query: {
      placeholderData: keepPreviousData,
      refetchInterval: () => (Date.now() < pollUntil ? 5000 : false),
    },
  });
  return (
    <div className="p-4">
      <h2 className="mb-1 text-lg font-semibold">Review</h2>
      <p className="mb-3 text-sm text-slate-600">
        Trips guessed from your location history and your imported flights. Only you see a
        suggestion until you accept it; accepting confirms and locks the trip, so later imports only
        flag it here instead of changing it.
      </p>
      <DetectBar onQueued={() => setPollUntil(Date.now() + 120_000)} />
      <DetectionSettings onQueued={() => setPollUntil(Date.now() + 120_000)} />
      <FlagsSection />
      <DuplicatesSection />
      {state.source && (
        <p className="mb-2 text-sm">
          Showing: {SOURCE_LABELS[state.source] ?? state.source}.{" "}
          <Link to={reviewUrl()} className="text-blue-700 underline">
            Show every suggestion
          </Link>
        </p>
      )}
      <QueryState query={list} what="suggested trips">
        {(rows) => <Queue rows={rows} />}
      </QueryState>
    </div>
  );
}

/** "Detect again", and why it may find nothing: no confirmed home with a pin (D-200). */
function DetectBar({ onQueued }: { onQueued: () => void }) {
  const me = useMe();
  const homes = useListHomePeriods(
    { person: me.person_id ?? undefined, status: ["confirmed"] },
    { query: { enabled: me.person_id !== null } },
  );
  const detect = useDetectTrips();
  const [queued, setQueued] = useState(false);
  const noHome =
    me.person_id === null ||
    (homes.data !== undefined && !homes.data.some((h) => h.lon !== null && h.lat !== null));
  return (
    <div className="mb-4 space-y-2 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <Button
          disabled={detect.isPending}
          onClick={() =>
            detect.mutate(undefined, {
              onSuccess: () => {
                setQueued(true);
                onQueued();
              },
            })
          }
        >
          Detect again
        </Button>
        <span className="text-slate-600">
          Runs by itself every night and after imports; run it now after changing your homes.
        </span>
      </div>
      {queued && (
        <p role="status">
          Looking for trips in all your history. New suggestions appear here as they are found (a
          few minutes on a long history).
        </p>
      )}
      {noHome && (
        <p className="rounded bg-amber-50 p-2 text-amber-900" data-testid="no-home">
          Nothing is found without a home: trips are only looked for on days covered by a confirmed
          home or long stay with a pin, and you have none.{" "}
          <Link to={homePaths.list} className="underline">
            Confirm or add your homes
          </Link>{" "}
          first.
        </p>
      )}
      <MutationError error={detect.error} what="detection" />
    </div>
  );
}

/** Confirmed trips whose source changed (rule 7): listed until resolved. A trip sheet's flag
 * opens "apply the sheet version" (item 43g, D-280); others are marked reviewed. `?flag=` or
 * `?trip=` opens those flags (the trip page links here). */
function FlagsSection() {
  const flags = useListReviewFlags();
  const [params] = useSearchParams();
  const open = openFlags(params);
  if (!flags.data?.length) return <MutationError error={flags.error} what="review flags" />;
  return (
    <section aria-label="Changed since you confirmed" className="mb-5">
      <h3 className="mb-2 font-medium">Changed since you confirmed ({flags.data.length})</h3>
      <ul className="space-y-2">
        {flags.data.map((flag) => (
          <FlagRow
            key={flag.id}
            flag={flag}
            opened={open.flag === flag.id || open.trip === flag.trip_id}
          />
        ))}
      </ul>
    </section>
  );
}

function FlagRow({ flag, opened }: { flag: FlagOut; opened: boolean }) {
  const client = useQueryClient();
  const resolve = useResolveReviewFlag();
  const { reason, lines } = flagLines(flag);
  const sheet = isSheetFlag(flag);
  const [showSheet, setShowSheet] = useState(opened);
  return (
    <li
      className="rounded border border-amber-200 bg-amber-50 p-2 text-sm"
      aria-label={`Flag on ${flag.trip_title}`}
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <Link to={paths.trip(flag.trip_id)} className="font-medium text-blue-800 underline">
          {flag.trip_title}
        </Link>
        <span className="text-slate-600">
          {reason} · {formatInZone(flag.created_at, "UTC")}
        </span>
      </div>
      {lines.map((line) => (
        <p key={line} className="mt-1">
          {line}
        </p>
      ))}
      <div className="mt-2">
        {sheet ? (
          <Button
            aria-expanded={showSheet}
            aria-label={`${showSheet ? "Hide" : "Review"} the sheet's changes: ${flag.trip_title}`}
            onClick={() => setShowSheet(!showSheet)}
          >
            {showSheet ? "Hide the sheet's changes" : "Review the sheet's changes"}
          </Button>
        ) : (
          <Button
            disabled={resolve.isPending}
            aria-label={`Mark reviewed: ${flag.trip_title}`}
            onClick={() =>
              resolve.mutate(
                { flagId: flag.id },
                { onSuccess: () => refreshReview(client, flag.trip_id) },
              )
            }
          >
            Mark reviewed
          </Button>
        )}
      </div>
      {sheet && showSheet && (
        <SheetApplyPanel flagId={flag.id} onDone={() => refreshReview(client, flag.trip_id)} />
      )}
      <MutationError error={resolve.error} what="the flag" />
    </li>
  );
}

type Accepted = { id: number; title: string };

function Queue({ rows }: { rows: CandidateOut[] }) {
  const client = useQueryClient();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const state = readReview(params);
  const [unit] = useDistanceUnit();
  const { mode } = useShellMode();
  const confirm = useConfirmCandidate();
  const reject = useRejectCandidate();
  const split = useSplitCandidate();
  const merge = useMergeCandidates();
  const attach = useAttachCandidate();
  const purposes = useListPurposes();
  const [accepted, setAccepted] = useState<Accepted[]>([]);
  const [panel, setPanel] = useState<BulkPanel | null>(null);
  const change = useBulkChange(accepted.map((a) => a.id));
  // The candidate whose reject waits for a second `r` (or the button), and the split point
  // being chosen (an index into the legs a split can follow).
  const [armed, setArmed] = useState<number | null>(null);
  const [splitAt, setSplitAt] = useState<number | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const cur = current(rows, state.id);
  const points = cur ? splitPoints(cur) : [];
  const busy =
    confirm.isPending || reject.isPending || split.isPending || merge.isPending || attach.isPending;
  const error = confirm.error ?? reject.error ?? split.error ?? merge.error ?? attach.error;

  const setCursor = (id: number | null) => {
    setArmed(null);
    setSplitAt(null);
    setParams(withCandidate(params, id), { replace: true });
  };
  const begin = () => {
    for (const m of [confirm, reject, split, merge, attach]) m.reset();
    setNotice(null);
    setArmed(null);
  };

  const accept = () => {
    if (!cur || busy) return;
    begin();
    const next = afterRemoval(rows, cur.id);
    confirm.mutate(
      { tripId: cur.id },
      {
        onSuccess: async (trip) => {
          setAccepted((list) => [
            ...list.filter((a) => a.id !== trip.id),
            { id: trip.id, title: trip.title },
          ]);
          setNotice(`Accepted “${trip.title}”: confirmed and locked.`);
          setCursor(next);
          await refreshReview(client, trip.id);
        },
      },
    );
  };
  const rejectNow = () => {
    if (!cur || busy) return;
    begin();
    const next = afterRemoval(rows, cur.id);
    const title = cur.title;
    reject.mutate(
      { tripId: cur.id },
      {
        onSuccess: async () => {
          setNotice(`Rejected “${title}”. It won't be suggested again.`);
          setCursor(next);
          await refreshReview(client);
        },
      },
    );
  };
  // D-250: a detection overlapping a trip you made is offered to it; adding is your choice.
  const addTo = (tripId?: number) => {
    const host = cur?.suggested_for.find((h) => tripId === undefined || h.id === tripId);
    if (!cur || !host || busy) return;
    begin();
    setSplitAt(null);
    const next = afterRemoval(rows, cur.id);
    attach.mutate(
      { tripId: cur.id, data: { trip_id: host.id } },
      {
        onSuccess: async (result) => {
          const count = (n: number, what: string) => `${n} ${what}${n === 1 ? "" : "s"}`;
          setNotice(
            `Added ${count(result.legs_added, "leg")} and ${count(result.stops_added, "stop")} to “${host.title}”.`,
          );
          setCursor(next);
          await refreshReview(client, host.id);
        },
      },
    );
  };
  const askReject = () => {
    if (!cur || busy) return;
    begin();
    setSplitAt(null);
    setArmed(cur.id);
  };
  const mergeWith = (direction: Direction) => {
    if (!cur || busy) return;
    begin();
    setSplitAt(null);
    const pair = mergePair(cur, direction);
    if ("refusal" in pair) {
      setNotice(pair.refusal);
      return;
    }
    merge.mutate(
      { data: { ids: pair.ids } },
      {
        onSuccess: async (merged) => {
          setNotice(`Merged into “${merged.title}”.`);
          setCursor(merged.id);
          await refreshReview(client, merged.id);
        },
      },
    );
  };
  const chooseSplit = () => {
    if (!cur || busy) return;
    begin();
    const refusal = splitRefusal(cur);
    if (refusal) {
      setNotice(refusal);
      return;
    }
    setSplitAt(0);
  };
  const splitAfter = (legId: number) => {
    if (!cur || busy) return;
    begin();
    split.mutate(
      { tripId: cur.id, data: { after_leg_id: legId } },
      {
        onSuccess: async ([first, second]) => {
          setNotice(`Split into “${first?.title}” and “${second?.title}”.`);
          setCursor(first?.id ?? null);
          await refreshReview(client);
        },
      },
    );
  };
  const move = (delta: number) => {
    if (splitAt !== null) {
      setSplitAt(Math.min(points.length - 1, Math.max(0, splitAt + delta)));
      return;
    }
    if (rows.length) setCursor(step(rows, cur?.id ?? null, delta));
  };
  const confirmPending = () => {
    if (armed !== null && armed === cur?.id) rejectNow();
    else if (splitAt !== null && points[splitAt]) splitAfter(points[splitAt].id);
    else if (cur) navigate(paths.trip(cur.id));
  };

  const openPanel = (next: BulkPanel) => {
    if (!accepted.length) {
      setNotice("Accept a suggestion first: t, u and 1–7 act on the trips you accepted here.");
      return;
    }
    setPanel(next);
  };
  const setPurposeByKey = (n: number) => {
    const purpose = purposeKeys(purposes.data)[n - 1];
    if (!purpose) return;
    if (!accepted.length) {
      openPanel("purpose");
      return;
    }
    change.run({ purpose_id: purpose.id }, `Purpose set to ${purpose.name}`);
  };

  useShortcuts(
    {
      j: () => move(1),
      k: () => move(-1),
      a: accept,
      A: () => addTo(),
      r: () => (armed !== null && armed === cur?.id ? rejectNow() : askReject()),
      m: () => mergeWith("next"),
      M: () => mergeWith("previous"),
      s: () =>
        splitAt !== null && points[splitAt] ? splitAfter(points[splitAt].id) : chooseSplit(),
      Enter: confirmPending,
      o: () => cur && navigate(paths.trip(cur.id)),
      t: () => openPanel("tag"),
      u: () => openPanel("purpose"),
      ...Object.fromEntries(
        [1, 2, 3, 4, 5, 6, 7].map((n) => [String(n), () => setPurposeByKey(n)]),
      ),
      Escape: (event) => {
        if (armed !== null) setArmed(null);
        else if (splitAt !== null) setSplitAt(null);
        else if (panel) {
          setPanel(null);
          if (event.target instanceof HTMLElement && isTypingTarget(event.target))
            event.target.blur();
        }
      },
    },
    rows.length > 0 || accepted.length > 0,
  );

  return (
    <>
      {accepted.length > 0 && (
        <section aria-label="Accepted here" className="mb-4">
          <h3 className="mb-1 font-medium">Accepted here ({accepted.length})</h3>
          <p className="mb-2 text-sm text-slate-600">
            Tag them or set their purpose together (t, u, 1–7).{" "}
            {accepted.map((a, index) => (
              <span key={a.id}>
                {index > 0 && ", "}
                <Link to={paths.trip(a.id)} className="text-blue-700 underline">
                  {a.title}
                </Link>
              </span>
            ))}
          </p>
          <BulkBar
            tripIds={accepted.map((a) => a.id)}
            listed={accepted}
            panel={panel}
            setPanel={setPanel}
            change={change}
            onClear={() => {
              setAccepted([]);
              setPanel(null);
            }}
          />
        </section>
      )}
      {mode === "desktop" && rows.length > 0 && (
        <p className="mb-2 text-xs text-slate-500" data-testid="review-keys">
          j / k move · a accept · Shift+A add to the trip it overlaps · r reject · m / Shift+M merge
          with the next / previous · s split · o open · ? every key
        </p>
      )}
      <p role="status" aria-live="polite" className="mb-2 text-sm">
        {notice}
      </p>
      <MutationError error={error} what="the suggestion" />
      {rows.length === 0 ? (
        <p className="text-sm text-slate-600">
          {state.source ? "No suggestions of this kind are waiting." : "Nothing to review."}
        </p>
      ) : (
        <>
          <h3 className="mb-2 font-medium">Suggested trips ({rows.length})</h3>
          <ol className="space-y-2" aria-label="Suggested trips">
            {rows.map((candidate) =>
              candidate.id === cur?.id ? (
                <CandidateDetail
                  key={candidate.id}
                  candidate={candidate}
                  unit={unit}
                  busy={busy}
                  armed={armed === candidate.id}
                  splitAt={splitAt}
                  onAccept={accept}
                  onAskReject={askReject}
                  onReject={rejectNow}
                  onCancelReject={() => setArmed(null)}
                  onMerge={mergeWith}
                  onSplit={splitAfter}
                  onAddTo={addTo}
                />
              ) : (
                <li key={candidate.id} aria-label={`Suggestion ${candidate.title}`}>
                  <button
                    type="button"
                    className="flex w-full flex-wrap items-baseline justify-between gap-2 rounded border px-3 py-2 text-left text-sm hover:bg-slate-50"
                    onClick={() => setCursor(candidate.id)}
                  >
                    <span className="font-medium">{candidate.title}</span>
                    <span className="text-slate-600">
                      {formatDateRange(candidate.start_date, candidate.end_date)}
                    </span>
                  </button>
                </li>
              ),
            )}
          </ol>
          {rows.length >= 500 && (
            <p className="mt-2 text-sm text-slate-600">
              Showing the first 500; accept or reject some to see the rest.
            </p>
          )}
        </>
      )}
    </>
  );
}

function CandidateDetail({
  candidate,
  unit,
  busy,
  armed,
  splitAt,
  onAccept,
  onAskReject,
  onReject,
  onCancelReject,
  onMerge,
  onSplit,
  onAddTo,
}: {
  candidate: CandidateOut;
  unit: ReturnType<typeof useDistanceUnit>[0];
  busy: boolean;
  armed: boolean;
  splitAt: number | null;
  onAccept: () => void;
  onAskReject: () => void;
  onReject: () => void;
  onCancelReject: () => void;
  onMerge: (direction: Direction) => void;
  onSplit: (legId: number) => void;
  onAddTo: (tripId: number) => void;
}) {
  const legs = orderedLegs(candidate);
  const evidence = evidenceLines(candidate, unit);
  const title = candidate.title;
  return (
    <li
      aria-label={`Suggestion ${title}`}
      aria-current="true"
      className="rounded border-2 border-blue-600 bg-white p-3 text-sm"
    >
      <div className="mb-1 flex flex-wrap items-baseline justify-between gap-2">
        <Link to={paths.trip(candidate.id)} className="font-medium text-blue-800 underline">
          {title}
        </Link>
        <span className="text-slate-600">
          {formatDateRange(candidate.start_date, candidate.end_date)}
        </span>
      </div>
      <p className="mb-2 text-xs text-slate-600">
        {SOURCE_LABELS[candidate.source] ?? candidate.source}
      </p>
      {candidate.suggested_for.length > 0 && (
        <section
          className="mb-2 rounded bg-sky-50 p-2 text-sky-900"
          aria-label="Overlaps a trip of yours"
        >
          {candidate.suggested_for.map((host) => (
            <div key={host.id} className="flex flex-wrap items-center gap-2">
              <span>
                Overlaps your trip{" "}
                <Link to={paths.trip(host.id)} className="underline">
                  {host.title}
                </Link>{" "}
                ({formatDateRange(host.start_date, host.end_date)}). Add these legs and stops to it,
                or accept this as a trip of its own.
              </span>
              <Button
                disabled={busy}
                onClick={() => onAddTo(host.id)}
                title="Shortcut: Shift+A"
                aria-label={`Add to ${host.title}`}
              >
                Add to “{host.title}”
              </Button>
            </div>
          ))}
        </section>
      )}
      {evidence.length > 0 && (
        <ul className="mb-2 list-disc pl-5" aria-label="Why it's suggested">
          {evidence.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      )}
      {legs.length > 0 && (
        <ol className="mb-2 space-y-1" aria-label="Legs">
          {legs.map((leg, index) => (
            <li key={leg.id}>
              <span>
                {legLine(leg, unit, {
                  first: index === 0,
                  last: index === legs.length - 1,
                  detected: candidate.detection !== null,
                })}
              </span>
              {index < legs.length - 1 && (
                <div
                  className={`my-1 flex flex-wrap items-center gap-2 border-t border-dashed pt-1 ${splitAt === index ? "border-blue-600" : "border-slate-200"}`}
                >
                  <Button
                    disabled={busy}
                    aria-label={`Split after leg ${index + 1}`}
                    onClick={() => onSplit(leg.id)}
                  >
                    Split here
                  </Button>
                  {splitAt === index && (
                    <span className="text-blue-800" role="status">
                      Split goes here: Enter or s to split, j / k to move, Esc to cancel.
                    </span>
                  )}
                </div>
              )}
            </li>
          ))}
        </ol>
      )}
      {candidate.stops.length > 0 && (
        <p className="mb-2 text-slate-700">
          Stops: {candidate.stops.map((s) => s.name || "Unnamed place").join(" · ")}
        </p>
      )}
      {armed ? (
        <fieldset
          className="flex flex-wrap items-center gap-2 rounded border-0 bg-red-50 p-2"
          aria-label="Confirm reject"
        >
          <span>
            Reject “{title}”? It won't be suggested again; the history it came from stays. (r or
            Enter again, Esc to cancel)
          </span>
          <Button variant="danger" disabled={busy} onClick={onReject}>
            Reject
          </Button>
          <Button onClick={onCancelReject}>Cancel</Button>
        </fieldset>
      ) : (
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" disabled={busy} onClick={onAccept} title="Shortcut: a">
            Accept
          </Button>
          <Button disabled={busy} onClick={onAskReject} title="Shortcut: r">
            Reject
          </Button>
          <Button
            disabled={busy || candidate.previous_id === null}
            onClick={() => onMerge("previous")}
            title="Shortcut: Shift+M"
          >
            Merge with previous
          </Button>
          <Button
            disabled={busy || candidate.next_id === null}
            onClick={() => onMerge("next")}
            title="Shortcut: m"
          >
            Merge with next
          </Button>
        </div>
      )}
    </li>
  );
}
