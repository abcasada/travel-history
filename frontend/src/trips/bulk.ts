/** Pure helpers for the trip list's bulk bar (`POST /trips/bulk`, D-89: all or nothing). */
import { ApiError } from "../api/client";
import type { BulkRefusalOut, PurposeOut, TripAccessOut, TripOut } from "../api/generated";

export type BulkPanel = "tag" | "purpose" | "people" | "visibility" | "offer" | "owner";

/** Which flag of a trip's permissions block (`policy.trip_access`, D-300) each bulk change needs:
 * the server asks the same rule per trip as for the single edit (D-89). Tags are the caller's
 * own contribution; purpose, people and visibility are the trip's core. */
export const PANEL_NEEDS: Record<BulkPanel, "contribute" | "edit" | "transfer" | "reassign"> = {
  tag: "contribute",
  purpose: "edit",
  people: "edit",
  visibility: "edit",
  // Offering them to someone else (item 35, D-360): only the owner's confirmed trips.
  offer: "transfer",
  // The Admin's direct owner change (item 47, D-500): confirmed trips the Admin can see.
  owner: "reassign",
};

/** A trip as the bar knows it: its permissions block when the page has it (the trip list does;
 * the review queue's just-accepted trips are the caller's own and carry none). */
export type BulkTrip = Pick<TripOut, "id" | "title"> & { access?: TripAccessOut };

/** The selected trips a change would be refused for, by their permissions block, so the bar
 * explains it before sending instead of offering it and showing the 403. Trips not in `listed`
 * (not loaded) or without a block are left to the server. */
export function blockedTrips(panel: BulkPanel, tripIds: number[], listed: BulkTrip[]): BulkTrip[] {
  const need = PANEL_NEEDS[panel];
  const chosen = new Set(tripIds);
  return listed.filter((t) => chosen.has(t.id) && t.access !== undefined && !t.access[need]);
}

/** Why `blockedTrips` holds them back, in the bar's words. */
export function blockedReason(panel: BulkPanel, count: number): string {
  const these = count === 1 ? "1 selected trip" : `${count.toLocaleString()} selected trips`;
  const need = PANEL_NEEDS[panel];
  if (need === "transfer") return `${these} can't be offered: you offer only trips you own.`;
  if (need === "reassign")
    return `${these} can't change owner here: only confirmed trips (not candidates) can.`;
  return need === "contribute"
    ? `${these} can't take your tags: you add tags only to trips you own or were on.`
    : `${these} can't take this change: only a trip's owner changes its purpose, people and visibility.`;
}

/** The API takes at most this many trips per bulk request (`BulkTripsIn.trip_ids`). */
export const MAX_BULK = 500;

/** The trips a 403 refused, with the server's reason for each (empty for any other error). */
export function refusals(error: unknown): BulkRefusalOut[] {
  if (!(error instanceof ApiError) || error.status !== 403) return [];
  const body = error.body as { refused?: unknown } | undefined;
  if (!Array.isArray(body?.refused)) return [];
  return body.refused.filter(
    (r): r is BulkRefusalOut =>
      typeof r === "object" &&
      r !== null &&
      typeof (r as BulkRefusalOut).trip_id === "number" &&
      typeof (r as BulkRefusalOut).reason === "string",
  );
}

/** Purposes in the order `1`-`7` pick them: active ones, by their sort order. */
export function purposeKeys(purposes: PurposeOut[] | undefined): PurposeOut[] {
  return (purposes ?? [])
    .filter((p) => !p.archived)
    .sort((a, b) => a.sort - b.sort || a.id - b.id)
    .slice(0, 7);
}

/** "1 trip" / "3 trips". */
export function trips(n: number): string {
  return n === 1 ? "1 trip" : `${n.toLocaleString()} trips`;
}
