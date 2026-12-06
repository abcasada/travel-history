import { usePreference } from "../prefs/usePreference";

/**
 * Distances are metres in the API; the page shows miles or kilometres, the signed-in user's
 * choice (preference `distance_unit`, every device; miles until they choose, D-210).
 */
export type DistanceUnit = "mi" | "km";

export const METERS_PER_MILE = 1609.344;

export function convert(meters: number, unit: DistanceUnit): number {
  return unit === "mi" ? meters / METERS_PER_MILE : meters / 1000;
}

/** "1,234 mi"; one decimal under 10, so a short hop doesn't read as 0. */
export function formatDistance(meters: number, unit: DistanceUnit): string {
  const value = convert(meters, unit);
  const digits = value < 10 ? 1 : 0;
  return `${value.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })} ${unit}`;
}

export function useDistanceUnit(): [DistanceUnit, (unit: DistanceUnit) => void] {
  const [stored, set] = usePreference<string>("distance_unit", "any", "mi");
  return [stored === "km" ? "km" : "mi", set];
}
