import type { DetectionSettingsValues, SettingBounds } from "../api/generated";
import { type DistanceUnit, METERS_PER_MILE } from "../stats/units";

/**
 * The trip detection settings form (trip-detection.md §11's table, D-250): plain-language
 * labels, values in the user's distance unit (miles and feet, or kilometres and metres), and
 * the same ranges the server checks (`GET /review/settings` sends them), so a value the form
 * accepts is never refused.
 */

export type NumberKey = Exclude<keyof DetectionSettingsValues, "night_start" | "night_end">;

type Scale = { unit: string; perApi: number; digits: number };

const FEET_PER_METRE = 1 / 0.3048;

export type SettingField = {
  key: NumberKey;
  label: string;
  hint: string;
  scale: (unit: DistanceUnit) => Scale;
};

const fixed =
  (unit: string, digits: number): SettingField["scale"] =>
  () => ({ unit, perApi: 1, digits });

export const NUMBER_FIELDS: SettingField[] = [
  {
    key: "home_radius_m",
    label: "Home radius",
    hint: "How far from home still counts as being at home.",
    scale: (u) =>
      u === "mi"
        ? { unit: "mi", perApi: 1 / METERS_PER_MILE, digits: 2 }
        : { unit: "m", perApi: 1, digits: 0 },
  },
  {
    key: "day_trip_min_km",
    label: "Day trip: minimum distance",
    hint: "A day out without a night away is a trip only if it gets at least this far from home.",
    scale: (u) =>
      u === "mi"
        ? { unit: "mi", perApi: 1000 / METERS_PER_MILE, digits: 1 }
        : { unit: "km", perApi: 1, digits: 1 },
  },
  {
    key: "day_trip_min_hours",
    label: "Day trip: minimum length",
    hint: "…and only if you are away at least this long.",
    scale: fixed("hours", 1),
  },
  {
    key: "stay_radius_m",
    label: "Stop: size",
    hint: "Staying within this distance counts as one stop.",
    scale: (u) =>
      u === "mi"
        ? { unit: "ft", perApi: FEET_PER_METRE, digits: 0 }
        : { unit: "m", perApi: 1, digits: 0 },
  },
  {
    key: "stay_min_minutes",
    label: "Stop: minimum time",
    hint: "Staying put this long makes a stop; being home this long ends a trip.",
    scale: fixed("minutes", 1),
  },
  {
    key: "min_mode_minutes",
    label: "Shortest change of travel mode",
    hint: "A walk or drive shorter than this is folded into the leg around it.",
    scale: fixed("minutes", 1),
  },
];

export type SettingsForm = Record<NumberKey, string> & { night_start: string; night_end: string };
export type SettingsErrors = Partial<Record<keyof SettingsForm, string>>;

function round(value: number, digits: number): number {
  const f = 10 ** digits;
  return Math.round(value * f) / f;
}

/** A setting in the form's unit, rounded for reading ("0.5", "656"). */
export function display(field: SettingField, apiValue: number, unit: DistanceUnit): string {
  const s = field.scale(unit);
  return String(round(apiValue * s.perApi, s.digits));
}

export function toForm(values: DetectionSettingsValues, unit: DistanceUnit): SettingsForm {
  const form = { night_start: values.night_start, night_end: values.night_end } as SettingsForm;
  for (const field of NUMBER_FIELDS) form[field.key] = display(field, values[field.key], unit);
  return form;
}

/** The accepted range in the form's unit, rounded inwards so its ends convert back inside. */
export function formBounds(
  field: SettingField,
  bounds: SettingBounds,
  unit: DistanceUnit,
): [number, number] {
  const s = field.scale(unit);
  const f = 10 ** s.digits;
  return [Math.ceil(bounds.min * s.perApi * f) / f, Math.floor(bounds.max * s.perApi * f) / f];
}

const TIME = /^([01]\d|2[0-3]):[0-5]\d$/;

export function validate(
  form: SettingsForm,
  bounds: Record<string, SettingBounds>,
  unit: DistanceUnit,
): SettingsErrors {
  const errors: SettingsErrors = {};
  for (const field of NUMBER_FIELDS) {
    const raw = form[field.key].trim();
    const value = Number(raw);
    const range = bounds[field.key];
    if (raw === "" || !Number.isFinite(value)) {
      errors[field.key] = "Enter a number.";
    } else if (range) {
      const [lo, hi] = formBounds(field, range, unit);
      if (value < lo || value > hi) {
        errors[field.key] = `Between ${lo} and ${hi} ${field.scale(unit).unit}.`;
      }
    }
  }
  for (const key of ["night_start", "night_end"] as const) {
    if (!TIME.test(form[key])) errors[key] = "Enter a time like 01:00.";
  }
  if (!errors.night_start && !errors.night_end && form.night_start >= form.night_end) {
    errors.night_end = "The night ends after it starts (it can't run past midnight).";
  }
  return errors;
}

/** What `PUT /review/settings` takes: every setting in the API's units. A number left as it
 * was shown keeps its exact value (the stored one or the default: 0.5 mi stays 805 m, not 804.672). */
export function toValues(
  form: SettingsForm,
  unit: DistanceUnit,
  shown: DetectionSettingsValues[] = [],
): DetectionSettingsValues {
  const values = {
    night_start: form.night_start,
    night_end: form.night_end,
  } as DetectionSettingsValues;
  for (const field of NUMBER_FIELDS) {
    const raw = form[field.key].trim();
    const same = shown.find((v) => raw === display(field, v[field.key], unit));
    values[field.key] = same ? same[field.key] : round(Number(raw) / field.scale(unit).perApi, 3);
  }
  return values;
}
