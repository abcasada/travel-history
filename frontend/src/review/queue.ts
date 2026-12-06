/** Pure rules of the review queue's cursor, merges and splits (unit-tested; ui.md §18.4). */
import type { CandidateOut, ReviewLegOut } from "../api/generated";

/** The candidate under the cursor: the URL's when it is listed, else the first. */
export function current(list: CandidateOut[], id: number | null): CandidateOut | null {
  return list.find((c) => c.id === id) ?? list[0] ?? null;
}

/** The candidate `delta` places away, held at the ends of the list. */
export function step(list: CandidateOut[], id: number | null, delta: number): number | null {
  if (!list.length) return null;
  const at = Math.max(
    0,
    list.findIndex((c) => c.id === id),
  );
  const next = Math.min(list.length - 1, Math.max(0, at + delta));
  return list[next]?.id ?? null;
}

/** Where the cursor goes when a candidate leaves the queue (accepted or rejected): the next
 * one, else the one before, else nowhere. */
export function afterRemoval(list: CandidateOut[], id: number): number | null {
  const at = list.findIndex((c) => c.id === id);
  if (at < 0) return list[0]?.id ?? null;
  return list[at + 1]?.id ?? list[at - 1]?.id ?? null;
}

export type Direction = "previous" | "next";

/** The pair to merge (earlier first, as the API keeps the earlier one), or why not. */
export function mergePair(
  candidate: CandidateOut,
  direction: Direction,
): { ids: [number, number] } | { refusal: string } {
  if (direction === "previous") {
    return candidate.previous_id === null
      ? { refusal: "This is your first suggestion: there is none before it to merge with." }
      : { ids: [candidate.previous_id, candidate.id] };
  }
  return candidate.next_id === null
    ? { refusal: "This is your last suggestion: there is none after it to merge with." }
    : { ids: [candidate.id, candidate.next_id] };
}

/** The legs in order; a split goes after any of them but the last. */
export function orderedLegs(candidate: CandidateOut): ReviewLegOut[] {
  return [...candidate.legs].sort((a, b) => a.sequence - b.sequence || a.id - b.id);
}

export function splitPoints(candidate: CandidateOut): ReviewLegOut[] {
  return orderedLegs(candidate).slice(0, -1);
}

/** Why the candidate can't be split here (the server may still refuse others, e.g. one with
 * notes or photos), or null. */
export function splitRefusal(candidate: CandidateOut): string | null {
  return splitPoints(candidate).length === 0
    ? "This suggestion has only one leg: there is nothing to split."
    : null;
}
