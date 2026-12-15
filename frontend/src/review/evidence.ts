/** What a candidate and a review flag say, in plain words (item 19). Evidence comes from the
 * owner's own history (counts and distances, never coordinates: trip-detection.md §11.10). */
import type { CandidateOut, FlagOut, ReviewLegOut } from "../api/generated";
import { formatInZone } from "../lib/time";
import { type DistanceUnit, formatDistance } from "../stats/units";
import { label, MODE_LABELS } from "../trips/labels";

type Facts = Record<string, unknown>;

function num(facts: Facts, key: string): number {
  const value = facts[key];
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

/** "1 night", "3 nights". */
export function plural(n: number, word: string): string {
  return `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
}

function zoneAt(legs: ReviewLegOut[], end: "start" | "end"): string {
  const leg = end === "start" ? legs[0] : legs[legs.length - 1];
  return (end === "start" ? leg?.start_tz : leg?.end_tz) || "UTC";
}

/** Why this is a suggested trip: one sentence per fact. */
export function evidenceLines(candidate: CandidateOut, unit: DistanceUnit): string[] {
  const detection = candidate.detection;
  const legs = [...candidate.legs].sort((a, b) => a.sequence - b.sequence);
  if (!detection) {
    const flights = legs.filter((leg) => leg.mode === "flight").length;
    if (candidate.source === "flight_import") {
      return [`Grouped from ${plural(flights, "imported flight")} close together in time.`];
    }
    if (candidate.source === "merged") return ["You merged two suggestions into this one."];
    return [];
  }
  const facts = (detection.evidence ?? {}) as Facts;
  const lines: string[] = [];
  if (detection.kind === "day") {
    lines.push(`A day trip: ${num(facts, "hours")} hours away, back home the same day.`);
  } else {
    const away = num(facts, "nights_away");
    const inferred = num(facts, "nights_inferred");
    lines.push(
      `${plural(away, "night")} away from home${
        inferred
          ? ` (${inferred} with no location that night, counted from where you were before and after)`
          : ""
      }.`,
    );
    const unknown = num(facts, "nights_unknown");
    if (unknown) lines.push(`${plural(unknown, "night")} with no location to go by.`);
  }
  const far = num(facts, "max_distance_km");
  if (far) lines.push(`Up to ${formatDistance(far * 1000, unit)} from home.`);
  const start = facts.start;
  if (start === "home") {
    lines.push(`Left home ${formatInZone(detection.start_utc, zoneAt(legs, "start"))}.`);
  } else if (start === "gap") {
    lines.push("It starts after a gap in your history, so the departure is a guess.");
  }
  const end = facts.end;
  if (end === "home") {
    lines.push(`Back home ${formatInZone(detection.end_utc, zoneAt(legs, "end"))}.`);
  } else if (end === "gap") {
    lines.push("Your history goes quiet for more than three days, so the end is a guess.");
  } else if (end === "data_end") {
    lines.push("Your history ends during this trip.");
  }
  if (facts.home_changed === true) {
    lines.push("It ends at a different home than it started from (a move).");
  }
  const timeline = num(facts, "legs_from_timeline");
  const points = num(facts, "legs_from_points");
  if (timeline || points) {
    const parts = [
      timeline ? `${plural(timeline, "leg")} from Google Timeline` : "",
      points ? `${plural(points, "leg")} from raw location points` : "",
    ].filter(Boolean);
    lines.push(`${parts.join(", ")}.`);
  }
  const matched = num(facts, "flights_matched");
  if (matched) lines.push(`${plural(matched, "flight")} matched to your imported flights.`);
  const absorbed = num(facts, "flight_legs_absorbed");
  if (absorbed)
    lines.push(`${plural(absorbed, "flight leg")} taken over from a flight suggestion.`);
  if (facts.split === true) lines.push("You split this from a larger suggestion.");
  if (facts.merged === true) lines.push("You merged two suggestions into this one.");
  return lines;
}

/** "Drive · Hays → Kansas City · Jun 5, 2019, 9:00 AM CDT · 267 mi". A detected trip's first
 * leg starts at home and its last ends there, with no stop for it (homes aren't stops). */
export function legLine(
  leg: ReviewLegOut,
  unit: DistanceUnit,
  ends: { first?: boolean; last?: boolean; detected?: boolean } = {},
): string {
  const origin = leg.origin || (ends.detected && ends.first ? "home" : "?");
  const destination = leg.destination || (ends.detected && ends.last ? "home" : "?");
  const flight = [leg.airline_name, leg.flight_number].filter(Boolean).join(" ");
  return [
    label(MODE_LABELS, leg.mode),
    `${origin} → ${destination}`,
    flight,
    formatInZone(leg.start_utc, leg.start_tz),
    leg.distance_m ? formatDistance(leg.distance_m, unit) : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

const FLAG_REASONS: Record<string, string> = {
  source_changed: "Its source changed",
  overlap: "It overlaps another trip",
  flight_unmatched: "A flight wasn't matched",
  other: "Needs a look",
};

function count(value: unknown): number {
  return Array.isArray(value) ? value.length : 0;
}

/** What a trip-sheet diff changes, e.g. "notes; 1 stop added; 2 legs changed". */
function sheetChanges(diff: Facts): string {
  const fields = Array.isArray(diff.trip)
    ? diff.trip.map((row) => String((row as Facts).field ?? "").replaceAll("_", " "))
    : [];
  const parts = [fields.filter(Boolean).join(", ")];
  for (const part of ["stops", "legs"] as const) {
    const rows = (diff[part] ?? {}) as Facts;
    const noun = part.slice(0, -1);
    if (count(rows.added)) parts.push(`${plural(count(rows.added), noun)} added`);
    if (count(rows.changed)) parts.push(`${plural(count(rows.changed), noun)} changed`);
  }
  if (count(diff.people_added)) parts.push(`${plural(count(diff.people_added), "person")} added`);
  if (count(diff.tags_added)) parts.push(`${plural(count(diff.tags_added), "tag")} added`);
  return parts.filter(Boolean).join("; ");
}

/** A flag raised by re-importing a trip spreadsheet: it can apply the sheet's version. */
export function isSheetFlag(flag: FlagOut): boolean {
  return flag.reason === "source_changed" && (flag.details as Facts)?.source === "trip_sheet";
}

/** A review flag in plain words: the reason, what changed, and what resolving it means. */
export function flagLines(flag: FlagOut): { reason: string; lines: string[] } {
  const details = (flag.details ?? {}) as Facts;
  const reason = FLAG_REASONS[flag.reason] ?? flag.reason;
  if (details.source === "trip_sheet") {
    const changes = sheetChanges((details.diff ?? {}) as Facts);
    return {
      reason,
      lines: [
        `A trip spreadsheet you imported says something else than this trip${changes ? `: ${changes}` : ""}.`,
        "You had changed the trip in the app, so the sheet's version wasn't applied. Review the sheet's changes to apply all, some or none of them.",
      ],
    };
  }
  if (details.source === "trip_sheet_marker") {
    // The tab's "Review" field (item 47): the importer's own note to come back to this trip.
    const note = typeof details.note === "string" ? details.note : "";
    return {
      reason: "Marked for review in a trip spreadsheet",
      lines: [
        note && !["yes", "y", "x", "true", "1"].includes(note.toLowerCase())
          ? `The spreadsheet says: “${note}”`
          : "The spreadsheet marked this trip to be checked.",
        "Mark it reviewed once you've checked it.",
      ],
    };
  }
  if (Array.isArray(details.flight_records)) {
    return {
      reason,
      lines: [
        `${plural(details.flight_records.length, "imported flight")} on this trip changed when you imported them again. The trip's legs stay as they are.`,
      ],
    };
  }
  if (details.history === "changed") {
    return {
      reason,
      lines: [
        "Your location history during this trip changed (new or re-imported data). The trip stays as you confirmed it.",
      ],
    };
  }
  return { reason, lines: [] };
}
