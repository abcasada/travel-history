import { Link, useSearchParams } from "react-router";
import {
  type TerritoryOut,
  type TerritoryStatsOut,
  useGetDistanceStats,
  useGetFlightStats,
  useGetTerritoryStats,
  useListPersons,
} from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { formatDate } from "../lib/time";
import { personLabel } from "../people/label";
import { paths } from "../trips/paths";
import { QueryState } from "../ui/QueryState";
import { DistanceStats } from "./DistanceStats";
import { FlightStats } from "./FlightStats";
import {
  distanceParams,
  LEVELS,
  readStatsFilter,
  type StatsFilter,
  type StatsLevel,
  statsParams,
  writeStatsFilter,
} from "./filter";
import { useDistanceUnit } from "./units";

const LIST_OF: Record<
  StatsLevel,
  keyof Pick<TerritoryStatsOut, "countries" | "regions" | "counties">
> = {
  country: "countries",
  region: "regions",
  county: "counties",
};

/** While trips are being recomputed in the background, ask again every few seconds. */
const PENDING_POLL_MS = 3000;

/**
 * `/stats`: territories visited (statistics.md §15.2, D-180). Counts of countries, states and
 * provinces and US counties for one person, from the trips the signed-in user can see, with
 * the first visit of each; the map colours the chosen level by how many trips went there and
 * marks the airports flown from or to (StatsLayers). Then distances and flights (§15.3, D-210).
 * Both shells: the desktop's Stats tab, the mobile Me tab.
 */
export function StatsPage() {
  const me = useMe();
  const [params, setParams] = useSearchParams();
  const filter = readStatsFilter(params);
  const set = (next: Partial<StatsFilter>) =>
    setParams(writeStatsFilter(params, { ...filter, ...next }), { replace: true });
  const noPerson = filter.person === null && me.person_id === null;
  const stats = useGetTerritoryStats(statsParams(filter), {
    query: {
      enabled: !noPerson,
      refetchInterval: (query) => ((query.state.data?.pending ?? 0) > 0 ? PENDING_POLL_MS : false),
    },
  });

  const [unit, setUnit] = useDistanceUnit();
  // The other sections' years too, so a year with only flights can be picked. Same queries
  // as the sections below (one request each).
  const enabled = { query: { enabled: !noPerson } };
  const distanceYears = useGetDistanceStats(distanceParams(filter), enabled).data?.years ?? [];
  const flightYears = useGetFlightStats(distanceParams(filter), enabled).data?.years ?? [];
  const years = [...new Set([...(stats.data?.years ?? []), ...distanceYears, ...flightYears])].sort(
    (a, b) => b - a,
  );

  return (
    <div className="p-4">
      <h2 className="mb-1 text-lg font-semibold">Statistics</h2>
      <p className="mb-3 text-sm text-slate-600">
        Territories visited and distances travelled, from the trips you can see. Territories count
        only a flight's airports.
      </p>
      <Filters filter={filter} set={set} years={years} />
      {noPerson ? (
        <p className="text-sm text-slate-600">
          Your account isn't linked to a person yet: choose someone above.
        </p>
      ) : (
        <>
          <section aria-labelledby="stats-territories">
            <h3 id="stats-territories" className="sr-only">
              Territories
            </h3>
            <QueryState query={stats} what="statistics">
              {(data) => <Territories data={data} filter={filter} set={set} />}
            </QueryState>
          </section>
          <DistanceStats filter={filter} set={set} unit={unit} setUnit={setUnit} />
          <FlightStats filter={filter} unit={unit} />
        </>
      )}
    </div>
  );
}

function Filters({
  filter,
  set,
  years,
}: {
  filter: StatsFilter;
  set: (next: Partial<StatsFilter>) => void;
  years: number[];
}) {
  const people = useListPersons();
  const shownYears =
    filter.year !== null && !years.includes(filter.year) ? [filter.year, ...years] : years;
  return (
    <div className="mb-4 flex flex-wrap items-end gap-3 text-sm">
      <label className="flex flex-col gap-1">
        Person
        <select
          className="rounded border px-2 py-1"
          value={filter.person ?? ""}
          onChange={(e) => set({ person: e.target.value ? Number(e.target.value) : null })}
        >
          <option value="">Me</option>
          {(people.data ?? [])
            .filter((p) => !p.is_me)
            .map((p) => (
              <option key={p.id} value={p.id}>
                {personLabel(p)}
              </option>
            ))}
        </select>
      </label>
      <label className="flex flex-col gap-1">
        Year
        <select
          className="rounded border px-2 py-1"
          value={filter.year ?? ""}
          onChange={(e) => set({ year: e.target.value ? Number(e.target.value) : null })}
        >
          <option value="">All years</option>
          {shownYears.map((y) => (
            <option key={y} value={y}>
              {y}
            </option>
          ))}
        </select>
      </label>
      <fieldset className="flex gap-3">
        <legend className="sr-only">Count</legend>
        {(
          [
            ["through", "Passed through"],
            ["stopped", "Stopped in"],
          ] as const
        ).map(([mode, label]) => (
          <label key={mode} className="flex items-center gap-1">
            <input
              type="radio"
              name="stats-mode"
              checked={filter.mode === mode}
              onChange={() => set({ mode })}
            />
            {label}
          </label>
        ))}
      </fieldset>
    </div>
  );
}

function Territories({
  data,
  filter,
  set,
}: {
  data: TerritoryStatsOut;
  filter: StatsFilter;
  set: (next: Partial<StatsFilter>) => void;
}) {
  const items = data[LIST_OF[filter.level]];
  const level = LEVELS.find((l) => l.level === filter.level) ?? LEVELS[0];
  return (
    <>
      {!data.boundaries_loaded && (
        <p className="mb-3 rounded bg-amber-50 p-2 text-sm" role="status">
          The server has no boundaries loaded yet, so nothing can be counted.
        </p>
      )}
      {data.pending > 0 && (
        <p className="mb-3 rounded bg-slate-50 p-2 text-sm" role="status">
          Updating {data.pending} {data.pending === 1 ? "trip" : "trips"}…
        </p>
      )}
      <h3 className="mb-2 font-medium">
        {personLabel(data.person)}
        {data.year !== null ? `, ${data.year}` : ""}
      </h3>
      <div className="mb-4 grid grid-cols-3 gap-2" role="tablist" aria-label="Level">
        {LEVELS.map(({ level: l, label }) => (
          <button
            key={l}
            type="button"
            role="tab"
            aria-selected={filter.level === l}
            className={`rounded border p-2 text-left ${
              filter.level === l ? "border-blue-600 bg-blue-50" : "hover:bg-slate-50"
            }`}
            onClick={() => set({ level: l })}
          >
            <span className="block text-2xl font-semibold" data-testid={`count-${l}`}>
              {data.counts[l]}
            </span>
            <span className="text-xs text-slate-600">{label}</span>
          </button>
        ))}
      </div>
      {items.length === 0 ? (
        <p className="text-sm text-slate-600">No {level?.plural} yet.</p>
      ) : (
        <ul className="divide-y rounded border" aria-label={level?.label}>
          {items.map((item) => (
            <TerritoryRow key={item.code} item={item} year={data.year} />
          ))}
        </ul>
      )}
    </>
  );
}

function TerritoryRow({ item, year }: { item: TerritoryOut; year: number | null }) {
  const firstTrip = item.trip_ids[0];
  const trips = item.trip_ids.length;
  const isNew = year !== null && item.first_ever.startsWith(String(year));
  return (
    <li className="flex items-baseline justify-between gap-2 px-3 py-2 text-sm">
      <span>
        {item.name}
        {item.region_code && (
          <span className="text-slate-500"> · {item.region_code.replace(/^US-/, "")}</span>
        )}
        {isNew && <span className="ml-1 rounded bg-green-100 px-1 text-xs">new</span>}
      </span>
      <span className="shrink-0 text-right text-slate-600">
        first {formatDate(item.first_date)} ·{" "}
        {firstTrip !== undefined ? (
          <Link to={paths.trip(firstTrip)} className="text-blue-700 underline">
            {trips} {trips === 1 ? "trip" : "trips"}
          </Link>
        ) : (
          "0 trips"
        )}
      </span>
    </li>
  );
}
