/** The detection settings form's units, ranges and checks (D-250). Synthetic values only. */
import { describe, expect, test } from "vitest";
import { NUMBER_FIELDS, toForm, toValues, validate } from "./settings";

const DEFAULTS = {
  home_radius_m: 805,
  day_trip_min_km: 80.5,
  day_trip_min_hours: 3,
  night_start: "01:00",
  night_end: "05:00",
  stay_radius_m: 200,
  stay_min_minutes: 20,
  min_mode_minutes: 3,
};
const BOUNDS = {
  home_radius_m: { min: 100, max: 10000 },
  day_trip_min_km: { min: 10, max: 2000 },
  day_trip_min_hours: { min: 0.5, max: 24 },
  stay_radius_m: { min: 25, max: 2000 },
  stay_min_minutes: { min: 5, max: 240 },
  min_mode_minutes: { min: 0.5, max: 60 },
};

describe("units", () => {
  test("miles and feet, or metres and kilometres", () => {
    expect(toForm(DEFAULTS, "mi")).toMatchObject({
      home_radius_m: "0.5",
      day_trip_min_km: "50",
      stay_radius_m: "656",
      day_trip_min_hours: "3",
    });
    expect(toForm(DEFAULTS, "km")).toMatchObject({
      home_radius_m: "805",
      day_trip_min_km: "80.5",
      stay_radius_m: "200",
    });
  });

  test("a value left as shown keeps its exact stored number; a changed one converts", () => {
    const form = toForm(DEFAULTS, "mi");
    expect(toValues(form, "mi", [DEFAULTS])).toEqual(DEFAULTS);
    expect(toValues({ ...form, home_radius_m: "1" }, "mi", [DEFAULTS]).home_radius_m).toBe(
      1609.344,
    );
    expect(toValues({ ...form, stay_radius_m: "100" }, "mi").stay_radius_m).toBe(30.48);
  });
});

describe("validation", () => {
  test("the defaults pass in either unit", () => {
    expect(validate(toForm(DEFAULTS, "mi"), BOUNDS, "mi")).toEqual({});
    expect(validate(toForm(DEFAULTS, "km"), BOUNDS, "km")).toEqual({});
  });

  test("ranges are shown in the form's unit and their ends convert back inside", () => {
    for (const unit of ["mi", "km"] as const) {
      for (const field of NUMBER_FIELDS) {
        const errors = validate({ ...toForm(DEFAULTS, unit), [field.key]: "-1" }, BOUNDS, unit);
        const message = errors[field.key] ?? "";
        const [, lo, hi] = /Between (\S+) and (\S+) /.exec(message) ?? [];
        expect(lo && hi).toBeTruthy();
        const values = toValues({ ...toForm(DEFAULTS, unit), [field.key]: lo }, unit);
        expect(values[field.key]).toBeGreaterThanOrEqual(BOUNDS[field.key].min);
        const top = toValues({ ...toForm(DEFAULTS, unit), [field.key]: hi }, unit);
        expect(top[field.key]).toBeLessThanOrEqual(BOUNDS[field.key].max);
      }
    }
  });

  test("numbers, times and the night window", () => {
    const form = toForm(DEFAULTS, "km");
    expect(validate({ ...form, home_radius_m: "abc" }, BOUNDS, "km")).toEqual({
      home_radius_m: "Enter a number.",
    });
    expect(validate({ ...form, home_radius_m: "" }, BOUNDS, "km").home_radius_m).toBe(
      "Enter a number.",
    );
    expect(validate({ ...form, night_start: "1am" }, BOUNDS, "km")).toEqual({
      night_start: "Enter a time like 01:00.",
    });
    expect(validate({ ...form, night_start: "05:00" }, BOUNDS, "km").night_end).toMatch(
      /ends after it starts/,
    );
    expect(validate({ ...form, night_start: "23:00", night_end: "23:30" }, BOUNDS, "km")).toEqual(
      {},
    );
  });
});
