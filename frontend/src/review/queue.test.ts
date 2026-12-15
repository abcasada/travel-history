/** Pure rules of the review queue: cursor, merge pairs, split points, words (item 19). */
import type { CandidateOut, FlagOut } from "../api/generated";
import { evidenceLines, flagLines, legLine, plural } from "./evidence";
import { listParams, readReview, reviewUrl, withCandidate } from "./paths";
import { afterRemoval, current, mergePair, splitPoints, splitRefusal, step } from "./queue";

const leg = (id: number, sequence: number) =>
  ({ id, sequence, mode: "drive", origin: "A", destination: "B" }) as CandidateOut["legs"][number];

const c = (id: number, over: Partial<CandidateOut> = {}) =>
  ({
    id,
    title: `Synthetic ${id}`,
    source: "detected",
    legs: [],
    stops: [],
    detection: null,
    previous_id: null,
    next_id: null,
    ...over,
  }) as CandidateOut;

const list = [c(1), c(2), c(3)];

test("the cursor: the URL's candidate when listed, else the first; held at the ends", () => {
  expect(current(list, 2)?.id).toBe(2);
  expect(current(list, 99)?.id).toBe(1);
  expect(current([], 1)).toBeNull();
  expect(step(list, 1, 1)).toBe(2);
  expect(step(list, 3, 1)).toBe(3);
  expect(step(list, 1, -1)).toBe(1);
  expect(step(list, null, 1)).toBe(2);
  expect(step([], null, 1)).toBeNull();
});

test("after a removal the cursor takes the next one, else the one before, else none", () => {
  expect(afterRemoval(list, 2)).toBe(3);
  expect(afterRemoval(list, 3)).toBe(2);
  expect(afterRemoval([c(5)], 5)).toBeNull();
  expect(afterRemoval(list, 42)).toBe(1);
});

test("merge pairs put the earlier candidate first; the ends refuse", () => {
  const middle = c(2, { previous_id: 1, next_id: 3 });
  expect(mergePair(middle, "previous")).toEqual({ ids: [1, 2] });
  expect(mergePair(middle, "next")).toEqual({ ids: [2, 3] });
  expect(mergePair(c(1, { next_id: 2 }), "previous")).toHaveProperty("refusal");
  expect(mergePair(c(3, { previous_id: 2 }), "next")).toHaveProperty("refusal");
});

test("splits go after any leg but the last, in sequence order", () => {
  const three = c(1, { legs: [leg(13, 3), leg(11, 1), leg(12, 2)] });
  expect(splitPoints(three).map((l) => l.id)).toEqual([11, 12]);
  expect(splitRefusal(three)).toBeNull();
  expect(splitRefusal(c(1, { legs: [leg(11, 1)] }))).toMatch(/only one leg/);
  expect(splitRefusal(c(1))).toMatch(/only one leg/);
});

test("the URL state keeps a positive id and a plain source, nothing else", () => {
  expect(readReview(new URLSearchParams("id=4&source=flight_import"))).toEqual({
    id: 4,
    source: "flight_import",
  });
  expect(readReview(new URLSearchParams("id=-1&source=a%20b"))).toEqual({ id: null, source: null });
  expect(withCandidate(new URLSearchParams("source=merged"), 7).toString()).toBe(
    "source=merged&id=7",
  );
  expect(withCandidate(new URLSearchParams("id=7"), null).toString()).toBe("");
  expect(reviewUrl({ source: "flight_import" })).toBe("/review?source=flight_import");
  expect(listParams({ id: null, source: null })).toEqual({ limit: 500 });
});

test("evidence: a day trip, a gap at the start, an end in silence, a move", () => {
  const day = c(1, {
    detection: {
      kind: "day",
      start_utc: "2019-06-05T14:00:00Z",
      end_utc: "2019-06-05T22:00:00Z",
      evidence: { hours: 8, max_distance_km: 100, start: "gap", end: "gap", home_changed: true },
    },
  });
  expect(evidenceLines(day, "km")).toEqual([
    "A day trip: 8 hours away, back home the same day.",
    "Up to 100 km from home.",
    "It starts after a gap in your history, so the departure is a guess.",
    "Your history goes quiet for more than three days, so the end is a guess.",
    "It ends at a different home than it started from (a move).",
  ]);
  const flights = c(2, {
    detection: {
      kind: "overnight",
      start_utc: "2019-06-05T14:00:00Z",
      end_utc: "2019-06-07T22:00:00Z",
      evidence: {
        nights_away: 1,
        nights_unknown: 2,
        end: "data_end",
        flights_matched: 2,
        flight_legs_absorbed: 1,
        legs_from_points: 1,
        merged: true,
      },
    },
  });
  expect(evidenceLines(flights, "mi")).toEqual([
    "1 night away from home.",
    "2 nights with no location to go by.",
    "Your history ends during this trip.",
    "1 leg from raw location points.",
    "2 flights matched to your imported flights.",
    "1 flight leg taken over from a flight suggestion.",
    "You merged two suggestions into this one.",
  ]);
  expect(evidenceLines(c(3, { source: "merged" }), "mi")).toEqual([
    "You merged two suggestions into this one.",
  ]);
  expect(plural(1, "night")).toBe("1 night");
});

test("flags from re-imported flights, and an unknown kind, in plain words", () => {
  const flag = {
    id: 1,
    trip_id: 2,
    trip_title: "Synthetic",
    trip_status: "confirmed",
    reason: "source_changed",
    details: { flight_records: [4, 5], import_batch: 3 },
    created_at: "2026-12-01T00:00:00Z",
    resolved_at: null,
  } as FlagOut;
  expect(flagLines(flag).lines[0]).toMatch(/^2 imported flights on this trip changed/);
  expect(flagLines({ ...flag, reason: "overlap", details: {} })).toEqual({
    reason: "It overlaps another trip",
    lines: [],
  });
});

test("a trip spreadsheet's Needs review marker shows its words (item 47)", () => {
  const flag = {
    id: 1,
    trip_id: 2,
    trip_title: "Synthetic",
    trip_status: "confirmed",
    reason: "other",
    details: { source: "trip_sheet_marker", note: "check the dates" },
    created_at: "2026-12-01T00:00:00Z",
    resolved_at: null,
  } as FlagOut;
  expect(flagLines(flag)).toEqual({
    reason: "Marked for review in a trip spreadsheet",
    lines: ["The spreadsheet says: “check the dates”", "Mark it reviewed once you've checked it."],
  });
  expect(flagLines({ ...flag, details: { ...flag.details, note: "Yes" } }).lines[0]).toBe(
    "The spreadsheet marked this trip to be checked.",
  );
});

test("a detected trip's legs from and to home say so; unknown ends elsewhere stay ?", () => {
  const out = {
    ...leg(1, 1),
    origin: "",
    destination: "Denver",
    start_utc: null,
    distance_m: null,
  };
  expect(legLine(out, "mi", { first: true, detected: true })).toBe("Drive · home → Denver");
  expect(legLine(out, "mi", { first: true })).toBe("Drive · ? → Denver");
});
