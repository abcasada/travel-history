import { Link } from "react-router";
import { type DistanceStatsOut, type TravelMode, useGetDistanceStats } from "../api/generated";
import { label, MODE_COLORS, MODE_LABELS } from "../trips/labels";
import { QueryState } from "../ui/QueryState";
import { vehiclePaths } from "../vehicles/paths";
import { distanceParams, type StatsFilter } from "./filter";
import { type DistanceUnit, formatDistance } from "./units";

/**
 * Distances on the statistics page (statistics.md §15.3, D-210): one person's distance by mode,
 * vehicle and year from the trips the signed-in user can see, from each leg's current saved
 * route (great circle for flights). Legs without a route are named, never estimated.
 */
export function DistanceStats({
  filter,
  set,
  unit,
  setUnit,
}: {
  filter: StatsFilter;
  set: (next: Partial<StatsFilter>) => void;
  unit: DistanceUnit;
  setUnit: (unit: DistanceUnit) => void;
}) {
  const stats = useGetDistanceStats(distanceParams(filter));
  return (
    <section aria-labelledby="stats-distances" className="mt-6">
      <div className="mb-2 flex items-baseline justify-between gap-2">
        <h3 id="stats-distances" className="font-medium">
          Distances
        </h3>
        <UnitToggle unit={unit} setUnit={setUnit} />
      </div>
      <QueryState query={stats} what="distances">
        {(data) => <Distances data={data} unit={unit} set={set} />}
      </QueryState>
    </section>
  );
}

export function UnitToggle({
  unit,
  setUnit,
}: {
  unit: DistanceUnit;
  setUnit: (unit: DistanceUnit) => void;
}) {
  return (
    <fieldset className="flex gap-1 text-xs">
      <legend className="sr-only">Units</legend>
      {(
        [
          ["mi", "Miles"],
          ["km", "Kilometres"],
        ] as const
      ).map(([value, name]) => (
        <button
          key={value}
          type="button"
          aria-pressed={unit === value}
          aria-label={name}
          className={`min-h-8 rounded border px-2 ${
            unit === value ? "border-blue-600 bg-blue-50" : "hover:bg-slate-50"
          }`}
          onClick={() => setUnit(value)}
        >
          {value}
        </button>
      ))}
    </fieldset>
  );
}

function Distances({
  data,
  unit,
  set,
}: {
  data: DistanceStatsOut;
  unit: DistanceUnit;
  set: (next: Partial<StatsFilter>) => void;
}) {
  const top = Math.max(1, ...data.by_mode.map((row) => row.distance_m));
  const topYear = Math.max(1, ...data.by_year.map((row) => row.distance_m));
  return (
    <>
      <p className="mb-3">
        <span className="text-2xl font-semibold" data-testid="distance-total">
          {formatDistance(data.total_m, unit)}
        </span>{" "}
        <span className="text-sm text-slate-600">
          over {data.legs} {data.legs === 1 ? "leg" : "legs"}
          {data.year !== null ? ` in ${data.year}` : ""}
        </span>
      </p>
      {data.by_mode.length > 0 && (
        <ul className="mb-3 space-y-1 text-sm" aria-label="By mode">
          {data.by_mode.map((row) => (
            <li key={row.mode} className="grid grid-cols-[5rem_1fr_auto] items-center gap-2">
              <span>{label(MODE_LABELS, row.mode)}</span>
              <span className="h-2 rounded bg-slate-100">
                <span
                  className="block h-2 rounded"
                  style={{
                    width: `${(row.distance_m / top) * 100}%`,
                    background: MODE_COLORS[row.mode as TravelMode] ?? "#64748b",
                  }}
                />
              </span>
              <span className="text-right tabular-nums">
                {formatDistance(row.distance_m, unit)}
              </span>
            </li>
          ))}
        </ul>
      )}
      {data.excluded.legs > 0 && (
        <p className="mb-3 rounded bg-amber-50 p-2 text-sm" role="note">
          {data.excluded.legs} {data.excluded.legs === 1 ? "leg has" : "legs have"} no saved route
          and {data.excluded.legs === 1 ? "isn't" : "aren't"} counted
          {` (${data.excluded.by_mode
            .map((row) => `${row.legs} ${label(MODE_LABELS, row.mode).toLowerCase()}`)
            .join(", ")}).`}
        </p>
      )}
      <h4 className="mb-1 text-sm font-medium">By vehicle</h4>
      {data.by_vehicle.length === 0 ? (
        <p className="mb-3 text-sm text-slate-600">No legs name a vehicle yet.</p>
      ) : (
        <ul className="mb-3 divide-y rounded border text-sm" aria-label="By vehicle">
          {data.by_vehicle.map((row) => (
            <li key={row.vehicle_id ?? "unseen"} className="flex justify-between gap-2 px-3 py-1">
              {/* Vehicles the reader can't see come as one row without an id (item 23). */}
              {row.vehicle_id === null ? (
                <span className="text-slate-600">{row.name}</span>
              ) : (
                <Link
                  to={vehiclePaths.vehicle(row.vehicle_id)}
                  className="text-blue-700 hover:underline"
                >
                  {row.name}
                </Link>
              )}
              <span className="tabular-nums">{formatDistance(row.distance_m, unit)}</span>
            </li>
          ))}
        </ul>
      )}
      {data.by_year.length > 0 && (
        <>
          <h4 className="mb-1 text-sm font-medium">By year</h4>
          <ul className="space-y-1 text-sm" aria-label="By year">
            {data.by_year.map((row) => (
              <li key={row.year}>
                <button
                  type="button"
                  className={`grid w-full grid-cols-[3.5rem_1fr_auto] items-center gap-2 rounded px-1 text-left hover:bg-slate-50 ${
                    data.year === row.year ? "bg-blue-50" : ""
                  }`}
                  aria-pressed={data.year === row.year}
                  onClick={() => set({ year: data.year === row.year ? null : row.year })}
                >
                  <span>{row.year}</span>
                  <span className="h-2 rounded bg-slate-100">
                    <span
                      className="block h-2 rounded bg-blue-600"
                      style={{ width: `${(row.distance_m / topYear) * 100}%` }}
                    />
                  </span>
                  <span className="tabular-nums">{formatDistance(row.distance_m, unit)}</span>
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
    </>
  );
}
