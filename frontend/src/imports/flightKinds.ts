/** The flight-history formats the imports page can upload (D-380), and the auto-detection by
 * header row. The detection rules mirror `detect_kind` in backend/travel/flights/formats.py; the
 * server checks the header again, so a wrong guess is refused with a reason, not imported. */
import type { Kind } from "../api/generated";

export type FlightKind = Extract<Kind, "myflightradar24" | "flighty" | "flights_template">;

export const FLIGHT_FORMATS: { kind: FlightKind; label: string; hint: string }[] = [
  {
    kind: "myflightradar24",
    label: "MyFlightRadar24",
    hint: "MyFlightRadar24: your profile, then Settings, then Export (CSV).",
  },
  {
    kind: "flighty",
    label: "Flighty",
    hint: "Flighty: Settings, then Export flights (CSV). Cancelled flights are skipped.",
  },
  {
    kind: "flights_template",
    label: "Flight template",
    hint: "The converted spreadsheet template (docs/flights/README.md).",
  },
];

export const FLIGHT_KINDS = new Set<string>(FLIGHT_FORMATS.map((f) => f.kind));

export function flightKindLabel(kind: string): string {
  return FLIGHT_FORMATS.find((f) => f.kind === kind)?.label ?? kind;
}

export function normalizeHeader(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

/** The cells of a CSV file's first line (quotes removed; a BOM is dropped). */
export function headerCells(text: string): string[] {
  const line = text.replace(/^﻿/, "").split(/\r?\n/, 1)[0] ?? "";
  const cells: string[] = [];
  let cell = "";
  let quoted = false;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (quoted) {
      if (ch === '"' && line[i + 1] === '"') {
        cell += '"';
        i++;
      } else if (ch === '"') quoted = false;
      else cell += ch;
    } else if (ch === '"') quoted = true;
    else if (ch === ",") {
      cells.push(cell);
      cell = "";
    } else cell += ch;
  }
  cells.push(cell);
  return cells;
}

const FLIGHTY_MARKERS = [
  "take_off_scheduled",
  "take_off_actual",
  "gate_departure_scheduled",
  "gate_departure_actual",
  "diverted_to",
];
const MFR24_MARKERS = ["flight_class", "flight_reason", "seat_number"];

/** Which format a header row belongs to, or null when it is none of them. */
export function detectFlightKind(header: string[]): FlightKind | null {
  const names = new Set(header.map(normalizeHeader));
  const has = (...wanted: string[]) => wanted.every((w) => names.has(w));
  const any = (wanted: string[]) => wanted.some((w) => names.has(w));
  if (has("from", "to") && any(FLIGHTY_MARKERS)) return "flighty";
  if (has("date", "from", "to") && any(MFR24_MARKERS)) return "myflightradar24";
  if (has("date", "from", "to")) return "flights_template";
  return null;
}

/** Read the first kilobytes of a file and detect its format. */
export async function detectFileKind(file: Blob): Promise<FlightKind | null> {
  const head = await file.slice(0, 4096).text();
  return detectFlightKind(headerCells(head));
}
