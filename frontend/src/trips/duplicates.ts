/** The duplicate check's words and the merge page's defaults (item 34, D-320). The server finds
 * the pairs and says what the caller may do with each (`action`, from the policy); this only
 * phrases it and picks which trip stays by default. */
import type { QueryClient } from "@tanstack/react-query";
import {
  getGetTripDuplicatesQueryKey,
  getGetTripQueryKey,
  getListNotesQueryKey,
  getListTripDuplicatesQueryKey,
  getListTripMediaQueryKey,
  getListTripTagsQueryKey,
  type TripDuplicateOut,
  type TripOut,
} from "../api/generated";
import { invalidateTrip } from "./cache";

type DuplicateTrip = TripDuplicateOut["other"];

function names(people: { display_name: string }[]): string {
  const list = people.map((p) => p.display_name);
  if (list.length <= 1) return list.join("");
  return `${list.slice(0, -1).join(", ")} and ${list[list.length - 1]}`;
}

/** "Both have Alice and Bob · 3 days overlap" */
export function whyLine(match: TripDuplicateOut): string {
  const days = `${match.overlap_days} ${match.overlap_days === 1 ? "day" : "days"} overlap`;
  const why =
    match.reason === "people"
      ? `both have ${names(match.shared_people)}`
      : "nobody is listed on one of them";
  return `${why.charAt(0).toUpperCase()}${why.slice(1)} · ${days}`;
}

export function ownerName(trip: DuplicateTrip): string {
  return trip.is_owner ? "your" : `${trip.owner.display_name}'s`;
}

/** The offer's button, or null when only someone else can act. */
export function actionLabel(match: TripDuplicateOut): string | null {
  switch (match.action) {
    case "merge":
      return "Merge…";
    case "join":
      return `Add this trip to ${ownerName(match.other)} trip…`;
    case "join_here":
      return "Add your trip to this one…";
    default:
      return null;
  }
}

/** Why nothing is offered: the other trip's owner decides about their own trip. */
export function noActionLine(match: TripDuplicateOut): string {
  const theirs = match.other.is_owner ? match.trip : match.other;
  return `${theirs.owner.display_name} can add their trip to this one from their trip.`;
}

/** [survivor, other]: of one owner's two trips the one made first stays (phases.md 8.3); of two
 * owners' trips the caller's own goes into the other one. The server's `default_survivor`. */
export function defaultSurvivor<
  T extends Pick<TripOut, "id" | "created_at" | "is_owner" | "owner">,
>(a: T, b: T): [T, T] {
  if (a.owner.id !== b.owner.id) {
    if (a.is_owner) return [b, a];
    if (b.is_owner) return [a, b];
  }
  const aFirst = a.created_at < b.created_at || (a.created_at === b.created_at && a.id <= b.id);
  return aFirst ? [a, b] : [b, a];
}

/** After "not the same trip", a merge or a join: every offer list, and the trips themselves. */
export function invalidateDuplicates(client: QueryClient, tripIds: number[]) {
  return Promise.all([
    client.invalidateQueries({ queryKey: getListTripDuplicatesQueryKey() }),
    ...tripIds.map((id) =>
      client.invalidateQueries({ queryKey: getGetTripDuplicatesQueryKey(id) }),
    ),
  ]);
}

/** The merged-away trip is gone: its cached queries are dropped, not refetched (that would ask
 * for a trip that no longer exists). Call before leaving the merge page, which still shows it. */
export function forgetMerged(client: QueryClient, otherId: number) {
  for (const queryKey of [
    getGetTripQueryKey(otherId),
    getGetTripDuplicatesQueryKey(otherId),
    getListTripTagsQueryKey(otherId),
    getListNotesQueryKey(otherId),
    getListTripMediaQueryKey(otherId),
  ]) {
    client.removeQueries({ queryKey });
  }
}

/** After a merge or a join, once on the survivor's page: it, every list and every offer. */
export function invalidateSurvivor(client: QueryClient, survivorId: number) {
  return Promise.all([
    invalidateDuplicates(client, [survivorId]),
    invalidateTrip(client, survivorId),
  ]);
}
