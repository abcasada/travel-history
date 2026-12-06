import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link } from "react-router";
import {
  type BakeoffDayOut,
  type CoverageRowOut,
  type EmptyHourOut,
  getGetBakeoffQueryKey,
  useGetBakeoff,
  useGetBakeoffDay,
  useListPreferences,
  useRefreshBakeoff,
  useSetPreference,
} from "../api/generated";
import { addDays, browserTimeZone, formatDay } from "./filter";

/** Series labels; the two groups are what the bake-off compares (tracking.md §9.3). */
export const SOURCE_LABEL: Record<string, string> = {
  google: "Google Timeline",
  tracking: "Self-hosted",
  google_raw: "Google raw signal",
  google_path: "Google path",
  owntracks: "OwnTracks",
  overland: "Overland",
  gpslogger: "GPSLogger",
  colota: "Colota",
  gpx: "GPX",
  other: "Other",
};

const label = (source: string) => SOURCE_LABEL[source] ?? source;

export function formatGap(seconds: number): string {
  const h = Math.floor(seconds / 3600);
  const m = Math.round((seconds % 3600) / 60);
  return h ? `${h} h ${String(m).padStart(2, "0")} min` : `${m} min`;
}

/** Consecutive empty hours as runs: "02:00, 3 h". Times come from the API in the day's zone. */
export function emptyRuns(hours: EmptyHourOut[]): string[] {
  const runs: { start: string; length: number; last: number }[] = [];
  for (const h of hours) {
    const run = runs[runs.length - 1];
    if (run && h.hour === run.last + 1) {
      run.length += 1;
      run.last = h.hour;
    } else {
      runs.push({ start: h.start.slice(11, 16), length: 1, last: h.hour });
    }
  }
  return runs.map((r) => (r.length === 1 ? r.start : `${r.start}, ${r.length} h`));
}

function yesterday(): string {
  return addDays(formatDay(new Date()), -1);
}

/** Bar of covered hours out of the day's hours (23 or 25 on a DST change). */
function HoursBar({ row, hours }: { row: CoverageRowOut | undefined; hours: number }) {
  const covered = row?.hours_covered ?? 0;
  const share = hours ? covered / hours : 0;
  return (
    <div className="flex items-center gap-2">
      <div className="h-2 w-20 shrink-0 rounded bg-slate-200" aria-hidden="true">
        <div
          className={`h-2 rounded ${share >= 0.9 ? "bg-emerald-600" : share >= 0.5 ? "bg-amber-500" : "bg-red-600"}`}
          style={{ width: `${Math.round(share * 100)}%` }}
        />
      </div>
      <span className="text-xs tabular-nums">
        {covered}/{hours} h{row ? ` · ${row.points.toLocaleString()} pts` : ""}
      </span>
    </div>
  );
}

function DayDetail({ day }: { day: string }) {
  const detail = useGetBakeoffDay(day);
  if (detail.isLoading) return <p className="text-xs text-slate-500">Loading…</p>;
  if (!detail.data) return <p className="text-xs text-red-700">Couldn't load this day.</p>;
  return (
    <ul className="space-y-1 text-xs">
      {detail.data.sources.map((s) => (
        <li key={s.source}>
          <span className="font-medium">{label(s.source)}:</span>{" "}
          {s.empty_hours.length === 0
            ? "no empty hours"
            : `empty ${emptyRuns(s.empty_hours).join("; ")}`}
        </li>
      ))}
    </ul>
  );
}

function DayRow({ day }: { day: BakeoffDayOut }) {
  const [open, setOpen] = useState(false);
  const bySource = new Map(day.sources.map((s) => [s.source, s]));
  const google = bySource.get("google");
  const tracking = bySource.get("tracking");
  const others = day.sources.filter((s) => s.source !== "google" && s.source !== "tracking");
  const worse =
    tracking !== undefined || google !== undefined
      ? (tracking?.hours_covered ?? 0) < (google?.hours_covered ?? 0)
      : false;
  return (
    <li className="border-b py-2" data-day={day.day}>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        <span className={`w-24 text-sm tabular-nums ${worse ? "text-red-700" : ""}`}>
          {day.day}
        </span>
        <div className="min-w-0">
          <div className="text-xs text-slate-500">Google</div>
          <HoursBar row={google} hours={day.hours_in_day} />
        </div>
        <div className="min-w-0">
          <div className="text-xs text-slate-500">Self-hosted</div>
          <HoursBar row={tracking} hours={day.hours_in_day} />
        </div>
        <button
          type="button"
          className="ml-auto text-xs text-blue-700 underline"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          {open ? "Hide" : "Empty hours"}
        </button>
      </div>
      {open && (
        <div className="mt-2 space-y-2 pl-2">
          <p className="text-xs text-slate-500">
            {day.tz} ({day.tz_source === "home" ? "home" : day.tz_source}) · {day.hours_in_day}{" "}
            hours
          </p>
          <ul className="text-xs">
            {[...(google ? [google] : []), ...(tracking ? [tracking] : []), ...others].map((s) => (
              <li key={s.source}>
                {label(s.source)}: {s.points.toLocaleString()} points, {s.hours_with_points} h with
                points, longest gap {formatGap(s.longest_gap_s)}
              </li>
            ))}
          </ul>
          <DayDetail day={day.day} />
        </div>
      )}
    </li>
  );
}

/** The tracking bake-off (tracking.md §9.3): daily coverage of self-hosted tracking against
 * Google Timeline, and the ≥ 95 %-of-days rule. Own data only. Both shells. */
export function BakeoffPage() {
  const queryClient = useQueryClient();
  const [to, setTo] = useState(yesterday);
  const [from, setFrom] = useState(() => addDays(yesterday(), -41));
  const params = { from, to };
  const report = useGetBakeoff(params);
  const refresh = useRefreshBakeoff({
    mutation: {
      onSuccess: () => queryClient.invalidateQueries({ queryKey: getGetBakeoffQueryKey(params) }),
    },
  });

  // Days without a home period or a nearby town fall back to the account's zone: default it
  // to this browser's zone once.
  const prefs = useListPreferences();
  const setPref = useSetPreference();
  const prefsData = prefs.data;
  const savePref = setPref.mutate;
  useEffect(() => {
    if (prefsData && !("time_zone" in prefsData)) {
      savePref({ key: "time_zone", data: { value: browserTimeZone() } });
    }
  }, [prefsData, savePref]);

  const summary = report.data?.summary;
  const days = [...(report.data?.days ?? [])].reverse();

  return (
    <div className="space-y-4 p-4">
      <div>
        <h2 className="text-lg font-semibold">Tracking bake-off</h2>
        <p className="text-sm text-slate-600">
          How well self-hosted tracking covers each day compared with Google Timeline. An hour
          counts as covered when it has a point, or when you stayed put between two points (or, for
          Google, inside a visit). Only you can see this.{" "}
          <Link to="/history" className="text-blue-700 underline">
            Back to history
          </Link>
        </p>
      </div>

      <div className="flex flex-wrap items-end gap-2 text-sm">
        <label className="flex flex-col">
          From
          <input
            type="date"
            className="rounded border px-2 py-1"
            value={from}
            max={to}
            onChange={(e) => e.target.value && setFrom(e.target.value)}
          />
        </label>
        <label className="flex flex-col">
          To
          <input
            type="date"
            className="rounded border px-2 py-1"
            value={to}
            min={from}
            onChange={(e) => e.target.value && setTo(e.target.value)}
          />
        </label>
        <button
          type="button"
          className="rounded-md border px-3 py-1"
          onClick={() => refresh.mutate({ data: { from, to } })}
          disabled={refresh.isPending}
        >
          {refresh.isPending ? "Recomputing…" : "Recompute"}
        </button>
      </div>
      {report.isError && (
        <p className="text-sm text-red-700">Couldn't load coverage (at most 400 days at once).</p>
      )}

      {summary && (
        <section className="rounded border p-3 text-sm" aria-label="Comparison">
          {summary.days_compared === 0 ? (
            <p>No self-hosted tracking in this range yet, so there is nothing to compare.</p>
          ) : (
            <>
              <p>
                Self-hosted covered at least as many hours as Google on{" "}
                <strong>
                  {summary.days_tracking_ok} of {summary.days_compared} days
                </strong>{" "}
                ({Math.round((summary.share ?? 0) * 1000) / 10} %) since{" "}
                {summary.first_tracking_day}.
              </p>
              <p className={summary.meets_rule ? "text-emerald-700" : "text-amber-700"}>
                {summary.meets_rule
                  ? "Coverage meets the rule"
                  : "Coverage doesn't meet the rule yet"}{" "}
                (at least {Math.round(summary.required_share * 100)} % of days, over at least{" "}
                {summary.required_days} days).
              </p>
            </>
          )}
          <p className="text-slate-500">
            Trip comparison (trips one source finds and the other misses): not built yet.
          </p>
        </section>
      )}

      {report.data && days.length === 0 && (
        <p className="text-sm text-slate-600">
          No coverage in this range. Reports are computed every night; use Recompute after an
          import.
        </p>
      )}
      <ul>
        {days.map((day) => (
          <DayRow key={day.day} day={day} />
        ))}
      </ul>
    </div>
  );
}
