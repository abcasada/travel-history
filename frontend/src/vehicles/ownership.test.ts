/** Ownership history rules (item 23): exactly one owner at any time, no gap, no overlap. */
import {
  changeHands,
  currentRow,
  EMPTY_PERIOD,
  toOwnershipPayload,
  validatePeriods,
} from "./ownership";

const ME = { ...EMPTY_PERIOD, owner: "person:3" };
const DEALER = { ...EMPTY_PERIOD, owner: "outside", outside_name: "Synthetic Motors" };

test("one open-ended owner is a valid history", () => {
  expect(validatePeriods([ME])).toEqual({});
  expect(validatePeriods([])).toEqual({ periods: "A vehicle needs an owner." });
});

test("each period needs an owner, and an outside owner a name", () => {
  expect(validatePeriods([EMPTY_PERIOD])).toEqual({ "periods.0.owner": "Choose who owned it." });
  expect(validatePeriods([{ ...DEALER, outside_name: " " }])).toEqual({
    "periods.0.outside_name": "Name the owner.",
  });
});

test("periods follow each other exactly: gaps and overlaps are refused", () => {
  const sold = { ...DEALER, to: "2020-01-01" };
  expect(validatePeriods([sold, { ...ME, from: "2020-01-01" }])).toEqual({});
  expect(validatePeriods([sold, { ...ME, from: "2020-02-01" }])).toEqual({
    "periods.1.from": "There's a gap: start the day the previous owner's period ends.",
  });
  expect(validatePeriods([sold, { ...ME, from: "2019-06-01" }])).toEqual({
    "periods.1.from": "Two owners at once: start the day the previous owner's period ends.",
  });
  expect(validatePeriods([DEALER, ME])).toEqual({
    "periods.0.to": "Say when it changed hands.",
    "periods.1.from": "Say when this owner got it.",
  });
  expect(validatePeriods([{ ...ME, from: "2020-01-01", to: "2020-01-01" }])).toEqual({
    "periods.0.to": "It changed hands before it was owned.",
  });
});

test("changing hands closes the open period and starts a new one that day", () => {
  expect(changeHands([ME], "2022-06-01")).toEqual([
    { ...ME, to: "2022-06-01" },
    { ...EMPTY_PERIOD, from: "2022-06-01" },
  ]);
});

test("today's owner, and the payload the API takes", () => {
  const rows = [
    { ...DEALER, outside_kind: "dealer" as const, to: "2020-01-01" },
    { ...ME, from: "2020-01-01" },
  ];
  expect(currentRow(rows, "2024-05-01")).toBe(rows[1]);
  expect(currentRow(rows, "2019-05-01")).toBe(rows[0]);
  expect(toOwnershipPayload(rows)).toEqual([
    {
      owner_person_id: null,
      outside_owner_name: "Synthetic Motors",
      outside_owner_kind: "dealer",
      valid_from: null,
      valid_to: "2020-01-01",
    },
    {
      owner_person_id: 3,
      outside_owner_name: "",
      outside_owner_kind: null,
      valid_from: "2020-01-01",
      valid_to: null,
    },
  ]);
});
