/** What the user picks from a flagged trip's sheet (item 43g, trip-sheet.md §28.14, D-280):
 * the trip fields, people, tags, stops and legs the sheet changes, and the rows it no longer has
 * that they ask to remove. Everything the sheet changes starts ticked; removals never do (rule
 * 6). A leg that starts or ends at a new stop takes the stop with it. */
import type { SheetApplyIn, SheetFlagReviewOut, SheetRowOut } from "../api/generated";

export type Picks = {
  trip_fields: Set<string>;
  people: Set<string>;
  tags: Set<string>;
  stops: Set<string>;
  legs: Set<string>;
  remove_stops: Set<number>;
  remove_legs: Set<number>;
};

export type PickKind = keyof Picks;

function keys(rows: SheetRowOut[]): string[] {
  return rows.flatMap((row) => (row.sheet_key ? [row.sheet_key] : []));
}

/** Every change the sheet offers (removals are a separate, explicit choice). */
export function allPicks(review: SheetFlagReviewOut): Picks {
  const diff = review.diff;
  return {
    trip_fields: new Set(diff?.trip.map((c) => c.field) ?? []),
    people: new Set(diff?.people_added ?? []),
    tags: new Set(diff?.tags_added ?? []),
    stops: new Set(diff ? keys([...diff.stops.added, ...diff.stops.changed]) : []),
    legs: new Set(diff ? keys([...diff.legs.added, ...diff.legs.changed]) : []),
    remove_stops: new Set(),
    remove_legs: new Set(),
  };
}

export function noPicks(): Picks {
  return {
    trip_fields: new Set(),
    people: new Set(),
    tags: new Set(),
    stops: new Set(),
    legs: new Set(),
    remove_stops: new Set(),
    remove_legs: new Set(),
  };
}

/** Tick or untick one item, keeping legs and the new stops they need together. */
export function toggle(
  picks: Picks,
  kind: PickKind,
  key: string | number,
  on: boolean,
  review: SheetFlagReviewOut,
): Picks {
  const next: Picks = { ...picks };
  const set = new Set<string | number>(picks[kind] as Set<string | number>);
  if (on) set.add(key);
  else set.delete(key);
  (next as Record<PickKind, Set<string | number>>)[kind] = set;
  const needs = review.leg_needs;
  if (kind === "legs" && on) {
    next.stops = new Set([...picks.stops, ...(needs[String(key)] ?? [])]);
  }
  if (kind === "stops" && !on) {
    next.legs = new Set([...next.legs].filter((leg) => !(needs[leg] ?? []).includes(String(key))));
  }
  return next;
}

/** The new stops a leg needs, by name, for "needs the new stop …". */
export function neededStopNames(review: SheetFlagReviewOut, legKey: string): string[] {
  const added = review.diff?.stops.added ?? [];
  return (review.leg_needs[legKey] ?? []).map(
    (key) => added.find((row) => row.sheet_key === key)?.name ?? key,
  );
}

export function count(picks: Picks): { changes: number; removals: number } {
  return {
    changes:
      picks.trip_fields.size +
      picks.people.size +
      picks.tags.size +
      picks.stops.size +
      picks.legs.size,
    removals: picks.remove_stops.size + picks.remove_legs.size,
  };
}

export function offered(review: SheetFlagReviewOut): number {
  return count(allPicks(review)).changes;
}

/** Whether the picks differ from what the panel started with (for `useUnsavedInput`). */
export function picksChanged(picks: Picks, start: Picks): boolean {
  return (Object.keys(start) as PickKind[]).some((kind) => {
    const a = picks[kind] as Set<string | number>;
    const b = start[kind] as Set<string | number>;
    return a.size !== b.size || [...a].some((v) => !b.has(v));
  });
}

export function applyBody(
  review: SheetFlagReviewOut,
  picks: Picks,
  createPeople: boolean,
): SheetApplyIn {
  return {
    seen: review.trip_updated_at,
    trip_fields: [...picks.trip_fields],
    people: [...picks.people],
    tags: [...picks.tags],
    stops: [...picks.stops],
    legs: [...picks.legs],
    remove_stops: [...picks.remove_stops],
    remove_legs: [...picks.remove_legs],
    create_people: createPeople,
  };
}

/** What a 409/422 from apply says in plain words. */
export function conflictMessage(body: unknown): string | null {
  if (!body || typeof body !== "object") return null;
  const b = body as { detail?: unknown; state?: unknown; stops?: unknown };
  if (b.state === "trip_changed") {
    return "The trip changed since you opened this. Below is what the sheet would change now; check your choices again.";
  }
  if (b.state === "newer_sheet") {
    return "A newer spreadsheet for this trip was imported meanwhile; review that one instead.";
  }
  return typeof b.detail === "string" ? b.detail : null;
}
