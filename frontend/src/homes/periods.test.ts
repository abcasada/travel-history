import { ApiError } from "../api/client";
import { makePeriod } from "./fixtures";
import {
  conflictsOf,
  evidenceLines,
  formatBound,
  fromDateInput,
  overlapNotes,
  periodRange,
  timeline,
  toDateInput,
} from "./periods";

test("a month or a year covers all of it: first day as a start, last day as an end", () => {
  expect(fromDateInput("1990", "year", "from")).toBe("1990-01-01");
  expect(fromDateInput("1990", "year", "to")).toBe("1990-12-31");
  expect(fromDateInput("2024-02", "month", "to")).toBe("2024-02-29");
  expect(fromDateInput("2023-02", "month", "to")).toBe("2023-02-28");
  expect(fromDateInput("2023-02", "month", "from")).toBe("2023-02-01");
  expect(fromDateInput("2023-02-17", "approximate", "from")).toBe("2023-02-17");
  expect(fromDateInput("2023-02-30", "day", "from")).toBeNull();
  expect(fromDateInput("90", "year", "from")).toBeNull();
  expect(fromDateInput("2023-13", "month", "from")).toBeNull();
  expect(toDateInput("1990-12-31", "year")).toBe("1990");
  expect(toDateInput("2003-05-31", "month")).toBe("2003-05");
  expect(toDateInput(null, "day")).toBe("");
});

test("ranges read as people say them", () => {
  expect(formatBound("1995-12-31", "year")).toBe("1995");
  expect(formatBound("2003-05-01", "month")).toMatch(/2003/);
  expect(formatBound("2003-05-17", "approximate")).toMatch(/^about /);
  expect(periodRange(makePeriod())).toBe("2010 – 2015");
  expect(periodRange(makePeriod({ valid_to: null }))).toBe("since 2010");
  expect(periodRange(makePeriod({ valid_from: null }))).toBe("until 2015");
});

test("evidence in plain words", () => {
  const lines = evidenceLines({
    first_night: "2024-01-01",
    last_night: "2024-06-30",
    nights_here: 160,
    known_nights: 170,
    share: 0.941,
    google_home_hint: true,
    move_gap: { last_night_before: "2023-12-20", first_night_here: "2024-01-01" },
    starts_with_data: true,
    open_ended: true,
  });
  expect(lines[0]).toBe("Slept here 160 nights of the 170 nights with a known place (94 %).");
  expect(lines.join(" ")).toMatch(/Moved between .* the date is approximate/);
  expect(lines.join(" ")).toMatch(/location history starts here/);
  expect(lines.join(" ")).toMatch(/Still here at the end/);
  expect(lines.join(" ")).toMatch(/Google Timeline also marked/);
  expect(evidenceLines({})).toEqual([]);
});

test("the timeline is oldest first with gaps where they fall", () => {
  const a = makePeriod({ id: 1, valid_from: "1985-01-01", valid_to: "1995-12-31" });
  const b = makePeriod({ id: 2, valid_from: "2024-01-01", valid_to: null });
  const always = makePeriod({ id: 3, valid_from: null, valid_to: "1980-12-31" });
  const stay = makePeriod({ id: 4, kind: "long_stay", valid_from: "1985-01-01" });
  const gap = { after_id: 1, before_id: 2, start: "1996-01-01", end: "2023-12-31", days: 10227 };
  const items = timeline([b, stay, a, always], [gap]);
  expect(items.map((i) => (i.type === "gap" ? "gap" : i.period.id))).toEqual([3, 1, 4, "gap", 2]);
});

test("overlap notes name the other period on both sides", () => {
  const a = makePeriod({ id: 1, label: "Synthetic Farm" });
  const b = makePeriod({ id: 2, label: "Synthetic Flat" });
  const notes = overlapNotes(
    [{ first_id: 1, second_id: 2, start: "2012-01-01", end: "2012-06-30" }],
    [a, b],
  );
  expect(notes.get(1)?.[0]).toMatch(/^Overlaps Synthetic Flat from /);
  expect(notes.get(2)?.[0]).toMatch(/^Overlaps Synthetic Farm/);
});

test("conflicts come from a 409 body only", () => {
  const body = { detail: "overlaps", conflicts: [{ id: 5, valid_from: null, valid_to: null }] };
  expect(conflictsOf(new ApiError(409, body))).toEqual(body.conflicts);
  expect(conflictsOf(new ApiError(422, body))).toEqual([]);
  expect(conflictsOf(null)).toEqual([]);
});
