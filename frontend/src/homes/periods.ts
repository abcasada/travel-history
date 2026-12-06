/** Pure rules for the home-history pages (item 16): dates with precision, evidence in plain
 * words, and the timeline with its gaps. Unit-tested without rendering. */
import type { GapOut, HomePeriodIn, HomePeriodOut, OverlapOut } from "../api/generated";
import { formatDate } from "../lib/time";

export type Precision = NonNullable<HomePeriodIn["from_precision"]>;
export type Kind = NonNullable<HomePeriodIn["kind"]>;

export const KIND_LABELS: Record<Kind, string> = { home: "Home", long_stay: "Long stay" };

/** What the editor offers; "exact" (a known moment) only shows on periods that already have it. */
export const PRECISION_LABELS: Record<Precision, string> = {
  day: "Day",
  month: "Month",
  year: "Year",
  approximate: "Approximate date",
  exact: "Exact day",
};

const MONTHS = /^(\d{4})-(\d{2})$/;
const DAY = /^(\d{4})-(\d{2})-(\d{2})$/;
const YEAR = /^\d{4}$/;

function lastDayOfMonth(year: number, month: number): number {
  return new Date(Date.UTC(year, month, 0)).getUTCDate();
}

/** A stored date as the editor's input for its precision: "2003", "2003-05" or "2003-05-17". */
export function toDateInput(date: string | null | undefined, precision: Precision): string {
  if (!date) return "";
  if (precision === "year") return date.slice(0, 4);
  if (precision === "month") return date.slice(0, 7);
  return date;
}

/**
 * The editor's input as a date to store, or null when it isn't one. A month or a year covers
 * all of it: a start is its first day, an end its last, so a period "1985 – 1995" really
 * reaches the end of 1995 and the gap check doesn't see a missing year.
 */
export function fromDateInput(
  text: string,
  precision: Precision,
  bound: "from" | "to",
): string | null {
  const value = text.trim();
  if (precision === "year") {
    if (!YEAR.test(value)) return null;
    return bound === "from" ? `${value}-01-01` : `${value}-12-31`;
  }
  if (precision === "month") {
    const m = MONTHS.exec(value);
    if (!m) return null;
    const month = Number(m[2]);
    if (month < 1 || month > 12) return null;
    const day = bound === "from" ? 1 : lastDayOfMonth(Number(m[1]), month);
    return `${m[1]}-${m[2]}-${String(day).padStart(2, "0")}`;
  }
  const d = DAY.exec(value);
  if (!d) return null;
  const [year, month, day] = [Number(d[1]), Number(d[2]), Number(d[3])];
  if (month < 1 || month > 12 || day < 1 || day > lastDayOfMonth(year, month)) return null;
  return value;
}

function monthName(date: string): string {
  const [y = 0, m = 1] = date.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, 1)).toLocaleDateString(undefined, {
    timeZone: "UTC",
    month: "long",
    year: "numeric",
  });
}

/** One end of a period as people say it: "1995", "May 2003", "about May 17, 2003". */
export function formatBound(date: string, precision: string): string {
  if (precision === "year") return date.slice(0, 4);
  if (precision === "month") return monthName(date);
  if (precision === "approximate") return `about ${formatDate(date)}`;
  return formatDate(date);
}

type Dated = Pick<HomePeriodOut, "valid_from" | "valid_to" | "from_precision" | "to_precision">;

/** "1985 – 1995", "since May 1, 2024", "until 1990", "always" (no dates at all). */
export function periodRange(p: Dated): string {
  const from = p.valid_from ? formatBound(p.valid_from, p.from_precision) : null;
  const to = p.valid_to ? formatBound(p.valid_to, p.to_precision) : null;
  if (from && to) return `${from} – ${to}`;
  if (from) return `since ${from}`;
  if (to) return `until ${to}`;
  return "no dates";
}

/** What a period is called in lists: its label, else the address, else the town near its pin. */
export function periodName(p: Pick<HomePeriodOut, "label" | "address" | "near">): string {
  return p.label || p.address || p.near || "Unnamed place";
}

type Evidence = {
  first_night?: string;
  last_night?: string;
  nights_here?: number;
  known_nights?: number;
  share?: number;
  google_home_hint?: boolean;
  move_gap?: { last_night_before?: string; first_night_here?: string };
  open_ended?: boolean;
  starts_with_data?: boolean;
};

function plural(n: number, word: string): string {
  return `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
}

/** Why detection suggested a period, in plain sentences (D-160's `evidence`). */
export function evidenceLines(raw: Record<string, unknown> | undefined): string[] {
  const e = (raw ?? {}) as Evidence;
  const lines: string[] = [];
  if (typeof e.nights_here === "number") {
    const known = typeof e.known_nights === "number" ? e.known_nights : null;
    const share = typeof e.share === "number" ? ` (${Math.round(e.share * 100)} %)` : "";
    lines.push(
      known === null
        ? `Slept here ${plural(e.nights_here, "night")}.`
        : `Slept here ${plural(e.nights_here, "night")} of the ${plural(known, "night")} with a known place${share}.`,
    );
  }
  if (e.first_night && e.last_night) {
    lines.push(`First night here ${formatDate(e.first_night)}, last ${formatDate(e.last_night)}.`);
  }
  if (e.move_gap?.last_night_before && e.move_gap.first_night_here) {
    lines.push(
      `Moved between ${formatDate(e.move_gap.last_night_before)} (last night at the previous place) and ${formatDate(e.move_gap.first_night_here)}; the nights between aren't known, so the date is approximate.`,
    );
  }
  if (e.starts_with_data) {
    lines.push("Your location history starts here, so you may have lived here longer.");
  }
  if (e.open_ended) lines.push("Still here at the end of your location history.");
  if (e.google_home_hint) lines.push("Google Timeline also marked this place as a home.");
  return lines;
}

export type TimelineItem = { type: "period"; period: HomePeriodOut } | { type: "gap"; gap: GapOut };

/** Sort key: open starts first ("since always"), then by start, homes before long stays. */
function startKey(date: string | null): string {
  return date ?? "0000-00-00";
}

/** Confirmed periods oldest first, with each reported gap placed where it falls. */
export function timeline(periods: HomePeriodOut[], gaps: GapOut[]): TimelineItem[] {
  const items: { key: string; order: number; item: TimelineItem }[] = [
    ...periods.map((period) => ({
      key: startKey(period.valid_from),
      order: period.kind === "home" ? 0 : 1,
      item: { type: "period", period } as TimelineItem,
    })),
    ...gaps.map((gap) => ({
      key: gap.start,
      order: 2,
      item: { type: "gap", gap } as TimelineItem,
    })),
  ];
  items.sort((a, b) => (a.key === b.key ? a.order - b.order : a.key < b.key ? -1 : 1));
  return items.map((x) => x.item);
}

/** For each period, the sentences about the disallowed overlaps it is part of. */
export function overlapNotes(
  overlaps: OverlapOut[],
  periods: HomePeriodOut[],
): Map<number, string[]> {
  const byId = new Map(periods.map((p) => [p.id, p]));
  const notes = new Map<number, string[]>();
  const add = (id: number, other: number, o: OverlapOut) => {
    const name = byId.get(other);
    const when =
      o.start && o.end
        ? ` from ${formatDate(o.start)} to ${formatDate(o.end)}`
        : o.start
          ? ` from ${formatDate(o.start)}`
          : "";
    const text = `Overlaps ${name ? periodName(name) : "another period"}${when}.`;
    notes.set(id, [...(notes.get(id) ?? []), text]);
  };
  for (const o of overlaps) {
    add(o.first_id, o.second_id, o);
    add(o.second_id, o.first_id, o);
  }
  return notes;
}

export type Conflict = { id: number; valid_from: string | null; valid_to: string | null };

/** The periods a 409 says this one overlaps (`{detail, conflicts}`), else []. */
export function conflictsOf(error: unknown): Conflict[] {
  const body = (error as { status?: number; body?: unknown } | null)?.body;
  if ((error as { status?: number } | null)?.status !== 409) return [];
  const list = (body as { conflicts?: unknown } | null)?.conflicts;
  return Array.isArray(list) ? (list as Conflict[]) : [];
}
