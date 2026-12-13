import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { getListImportsQueryKey, type ImportBatchOut } from "../api/generated";
import { useUnsavedInput } from "../auth/unsaved";
import { formatBytes } from "../pages/History";
import { pickFiles } from "../platform/files";
import { type Progress, uploadFile } from "../upload/chunkedUpload";
import {
  detectFileKind,
  FLIGHT_FORMATS,
  FLIGHT_KINDS,
  type FlightKind,
  flightKindLabel,
} from "./flightKinds";

export const CSV_ACCEPT = ".csv,text/csv";
const AUTO = "auto";

const STATUS_LABELS: Record<string, string> = {
  queued: "Waiting to be read",
  processing: "Reading…",
  done: "Imported",
  duplicate: "Same file as an earlier import",
  failed: "Couldn't be read",
};

type Summary = {
  rows?: number;
  resolved?: number;
  unmatched?: number;
  skipped?: number;
  records?: { new?: number; changed?: number; identical?: number };
  grouping?: { trips_flagged?: number; not_your_trip?: number };
};

/** Flight histories exported from MyFlightRadar24 or Flighty (D-380) and the converted flight
 * template: pick the format or let the header decide, upload, then read the outcome in the list.
 * The flights land as the owner's flight records and are grouped into trips like the template's. */
export function FlightImports({ batches }: { batches: ImportBatchOut[] }) {
  const queryClient = useQueryClient();
  const [choice, setChoice] = useState<FlightKind | typeof AUTO>(AUTO);
  const [progress, setProgress] = useState<Progress | null>(null);
  const [error, setError] = useState<string | null>(null);
  useUnsavedInput(progress !== null);
  const hint = FLIGHT_FORMATS.find((f) => f.kind === choice)?.hint;

  async function upload() {
    setError(null);
    const [file] = await pickFiles({ accept: CSV_ACCEPT });
    if (!file) return;
    if (!/\.csv$/i.test(file.name)) {
      setError("Choose the .csv file the app exported.");
      return;
    }
    const kind = choice === AUTO ? await detectFileKind(file) : choice;
    if (!kind) {
      setError(
        "Couldn't tell which app this file came from. Choose its format in the list, then upload it again.",
      );
      return;
    }
    try {
      setProgress({ sentBytes: 0, totalBytes: file.size });
      await uploadFile(file, kind, setProgress);
    } catch {
      setError("The upload failed. Check your connection and try again; it will resume.");
    } finally {
      setProgress(null);
      await queryClient.invalidateQueries({ queryKey: getListImportsQueryKey() });
    }
  }

  return (
    <section aria-labelledby="flight-imports-heading" className="mt-8">
      <h2 id="flight-imports-heading" className="mb-1 text-lg font-semibold">
        Import flights from an app
      </h2>
      <p className="mb-3 text-sm text-slate-600">
        Upload the CSV your flight app exported. The flights are matched to airports, airlines and
        aircraft by their date and grouped into trips for you to review on{" "}
        <Link to="/flights" className="text-blue-700 hover:underline">
          Flights
        </Link>
        . Importing a newer export adds new flights and updates changed ones; it never removes a
        flight, and a trip you have confirmed is only flagged for review.
      </p>
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-2 text-sm">
          Format
          <select
            className="rounded-md border px-2 py-2 text-sm"
            value={choice}
            onChange={(event) => setChoice(event.target.value as FlightKind | typeof AUTO)}
            disabled={progress !== null}
          >
            <option value={AUTO}>Detect from the file</option>
            {FLIGHT_FORMATS.map((f) => (
              <option key={f.kind} value={f.kind}>
                {f.label}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className="rounded-md bg-blue-700 px-3 py-2 text-sm font-medium text-white disabled:opacity-50"
          onClick={upload}
          disabled={progress !== null}
        >
          Upload a flight export…
        </button>
      </div>
      {hint && <p className="mb-3 text-xs text-slate-500">{hint}</p>}
      {progress && (
        <div className="mb-3" role="status">
          <progress className="w-full" max={progress.totalBytes} value={progress.sentBytes} />
          <span className="text-sm">
            Uploading {formatBytes(progress.sentBytes)} of {formatBytes(progress.totalBytes)}
          </span>
        </div>
      )}
      {error && (
        <p className="mb-3 text-sm text-red-700" role="alert">
          {error}
        </p>
      )}
      <h3 className="mt-5 mb-2 font-medium">Your flight imports</h3>
      <FlightBatchList batches={batches} />
    </section>
  );
}

export function isFlightBatch(batch: ImportBatchOut): boolean {
  return FLIGHT_KINDS.has(batch.kind);
}

function outcome(batch: ImportBatchOut): string {
  if (batch.status === "failed") return batch.error || "Couldn't be read";
  if (batch.status !== "done") return STATUS_LABELS[batch.status] ?? batch.status;
  const s = batch.summary as Summary;
  const parts = [`${s.rows ?? 0} flights read`];
  if (s.unmatched) parts.push(`${s.unmatched} need attention`);
  if (s.skipped) parts.push(`${s.skipped} skipped (cancelled)`);
  const r = s.records;
  if (r && (r.identical ?? 0) > 0 && !r.new && !r.changed) parts.push("nothing new");
  else if (r) parts.push(`${r.new ?? 0} new, ${r.changed ?? 0} updated`);
  const g = s.grouping;
  if (g?.trips_flagged) parts.push(`${g.trips_flagged} trip(s) sent to review`);
  // Rule 7 never touches another owner's trip: a flight on a trip that was transferred or
  // joined is updated in the flight list only (D-400).
  if (g?.not_your_trip) parts.push(`${g.not_your_trip} on trips no longer yours, left as they are`);
  return parts.join(", ");
}

function FlightBatchList({ batches }: { batches: ImportBatchOut[] }) {
  if (batches.length === 0) return <p className="text-sm text-slate-600">No flight imports yet.</p>;
  return (
    <ul className="divide-y rounded border">
      {batches.map((batch) => (
        <li key={batch.id} data-import-id={batch.id} className="px-3 py-2">
          <span className="block text-sm font-medium">
            {batch.original_name ?? `Flights ${batch.id}`}
          </span>
          <span className="block text-xs text-slate-500">
            {flightKindLabel(batch.kind)} · {STATUS_LABELS[batch.status] ?? batch.status} ·{" "}
            {new Date(batch.created_at).toLocaleString()}
            {batch.size_bytes !== null && ` · ${formatBytes(batch.size_bytes)}`}
          </span>
          {batch.status !== "queued" && batch.status !== "processing" && (
            <span
              className={`block text-xs ${batch.status === "failed" ? "text-red-700" : "text-slate-600"}`}
            >
              {outcome(batch)}
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}
