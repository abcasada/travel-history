import { Link } from "react-router";
import {
  type FlightRefOut,
  type FlightStatsOut,
  type NamedCountOut,
  useGetFlightStats,
} from "../api/generated";
import { formatDate } from "../lib/time";
import { paths } from "../trips/paths";
import { QueryState } from "../ui/QueryState";
import { distanceParams, type StatsFilter } from "./filter";
import { type DistanceUnit, formatDistance } from "./units";

/**
 * Flights on the statistics page (statistics.md §15.3, D-210): one person's flights from the
 * trips the signed-in user can see: counts, great-circle distance, longest and shortest,
 * airports (also on the map, StatsLayers), airlines, aircraft types, cabin classes and routes.
 */
export function FlightStats({ filter, unit }: { filter: StatsFilter; unit: DistanceUnit }) {
  const stats = useGetFlightStats(distanceParams(filter));
  return (
    <section aria-labelledby="stats-flights" className="mt-6">
      <h3 id="stats-flights" className="mb-2 font-medium">
        Flights
      </h3>
      <QueryState query={stats} what="flight statistics">
        {(data) =>
          data.flights === 0 ? (
            <p className="text-sm text-slate-600">No flights{year(data)}.</p>
          ) : (
            <Flights data={data} unit={unit} />
          )
        }
      </QueryState>
    </section>
  );
}

function year(data: FlightStatsOut) {
  return data.year !== null ? ` in ${data.year}` : "";
}

function Flights({ data, unit }: { data: FlightStatsOut; unit: DistanceUnit }) {
  const tiles: [string, string, string][] = [
    ["flights", String(data.flights), data.flights === 1 ? "Flight" : "Flights"],
    ["airports", String(data.airports.length), "Airports"],
    ["airlines", String(data.airlines.filter((a) => a.id !== null).length), "Airlines"],
    ["distance", formatDistance(data.distance_m, unit), "Flown"],
  ];
  return (
    <>
      <div className="mb-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
        {tiles.map(([key, value, name]) => (
          <div key={key} className="rounded border p-2">
            <span className="block text-xl font-semibold" data-testid={`flight-${key}`}>
              {value}
            </span>
            <span className="text-xs text-slate-600">{name}</span>
          </div>
        ))}
      </div>
      {data.measured < data.flights && (
        <p className="mb-3 text-sm text-slate-600" role="note">
          {data.flights - data.measured} of the flights{" "}
          {data.flights - data.measured === 1 ? "has" : "have"} no airports and{" "}
          {data.flights - data.measured === 1 ? "isn't" : "aren't"} in the distance.
        </p>
      )}
      <dl className="mb-3 grid grid-cols-[auto_1fr] gap-x-3 text-sm">
        <Extreme term="Longest" flight={data.longest} unit={unit} />
        <Extreme term="Shortest" flight={data.shortest} unit={unit} />
      </dl>
      <div className="grid gap-3 sm:grid-cols-2">
        <CountList
          name="Airports"
          rows={data.airports.map((a) => ({
            key: a.id,
            label: `${a.code} · ${a.municipality || a.name}`,
            title: a.name,
            n: a.visits,
          }))}
        />
        <CountList name="Airlines" rows={named(data.airlines)} />
        <CountList name="Aircraft" rows={named(data.aircraft)} />
        <CountList
          name="Cabin classes"
          rows={data.cabin_classes.map((c) => ({
            key: c.cabin_class || "none",
            label: c.label,
            n: c.flights,
          }))}
        />
        <CountList
          name="Routes"
          rows={data.routes.map((r) => ({
            key: r.airports.join("-"),
            label: `${r.airports.join(" ⇄ ")}${
              r.distance_m !== null && r.distance_m !== undefined
                ? ` · ${formatDistance(r.distance_m, unit)}`
                : ""
            }`,
            n: r.flights,
          }))}
        />
      </div>
    </>
  );
}

function named(rows: NamedCountOut[]) {
  return rows.map((r) => ({
    key: r.id ?? "none",
    label: r.code ? `${r.name} (${r.code})` : r.name,
    n: r.flights,
  }));
}

function Extreme({
  term,
  flight,
  unit,
}: {
  term: string;
  flight: FlightRefOut | null | undefined;
  unit: DistanceUnit;
}) {
  if (!flight) return null;
  return (
    <>
      <dt className="text-slate-600">{term}</dt>
      <dd data-testid={`flight-${term.toLowerCase()}`}>
        <Link to={paths.trip(flight.trip_id)} className="text-blue-700 underline">
          {flight.origin} → {flight.destination}
        </Link>{" "}
        {formatDistance(flight.distance_m, unit)} · {formatDate(flight.date)}
        {flight.flight_number ? ` · ${flight.flight_number}` : ""}
      </dd>
    </>
  );
}

function CountList({
  name,
  rows,
}: {
  name: string;
  rows: { key: string | number; label: string; title?: string; n: number }[];
}) {
  if (rows.length === 0) return null;
  return (
    <div>
      <h4 className="mb-1 text-sm font-medium">{name}</h4>
      <ul className="max-h-60 divide-y overflow-y-auto rounded border text-sm" aria-label={name}>
        {rows.map((row) => (
          <li key={row.key} className="flex justify-between gap-2 px-3 py-1" title={row.title}>
            <span className="min-w-0 truncate">{row.label}</span>
            <span className="shrink-0 tabular-nums text-slate-600">{row.n}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
