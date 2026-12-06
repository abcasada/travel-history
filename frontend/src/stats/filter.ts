/**
 * The statistics page's filter lives in the URL (`/stats?person=3&year=2019&mode=stopped&level=region`),
 * so the list pane and the map's choropleth (StatsLayers) read the same state and a view can
 * be bookmarked (frontend-patterns.md §2).
 */

export type StatsMode = "through" | "stopped";
export type StatsLevel = "country" | "region" | "county";

export type StatsFilter = {
  /** Whose statistics; null = the signed-in user's own person. */
  person: number | null;
  year: number | null;
  mode: StatsMode;
  level: StatsLevel;
};

export const statsPath = "/stats";

export const LEVELS: readonly { level: StatsLevel; label: string; plural: string }[] = [
  { level: "country", label: "Countries", plural: "countries" },
  { level: "region", label: "States and provinces", plural: "states and provinces" },
  { level: "county", label: "US counties", plural: "US counties" },
];

function positive(value: string | null): number | null {
  const n = Number(value);
  return value && Number.isInteger(n) && n > 0 ? n : null;
}

export function readStatsFilter(params: URLSearchParams): StatsFilter {
  const year = positive(params.get("year"));
  const level = params.get("level");
  return {
    person: positive(params.get("person")),
    year: year !== null && year >= 1900 && year <= 2200 ? year : null,
    mode: params.get("mode") === "stopped" ? "stopped" : "through",
    level: level === "region" || level === "county" ? level : "country",
  };
}

/** New search params with the filter applied; defaults are left out of the URL. */
export function writeStatsFilter(params: URLSearchParams, filter: StatsFilter): URLSearchParams {
  const next = new URLSearchParams(params);
  const values: [string, string | null][] = [
    ["person", filter.person === null ? null : String(filter.person)],
    ["year", filter.year === null ? null : String(filter.year)],
    ["mode", filter.mode === "through" ? null : filter.mode],
    ["level", filter.level === "country" ? null : filter.level],
  ];
  for (const [key, value] of values) {
    if (value) next.set(key, value);
    else next.delete(key);
  }
  return next;
}

/** Query parameters for `GET /stats/territories` (the level is the shapes endpoint's). */
export function statsParams(filter: StatsFilter) {
  return {
    ...(filter.person !== null ? { person_id: filter.person } : {}),
    ...(filter.year !== null ? { year: filter.year } : {}),
    mode: filter.mode,
  };
}

/** Query parameters for `GET /stats/distances` and `/stats/flights` (no mode: it's the
 * territories' rule). */
export function distanceParams(filter: StatsFilter) {
  return {
    ...(filter.person !== null ? { person_id: filter.person } : {}),
    ...(filter.year !== null ? { year: filter.year } : {}),
  };
}
