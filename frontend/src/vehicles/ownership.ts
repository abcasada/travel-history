/**
 * A vehicle's ownership history as form rows (data-model.md §5.4): exactly one owner at any
 * time, so periods follow each other with no gap and no overlap. `to` is the day it changed
 * hands: the next owner's `from` (the API's `valid_to` is exclusive). Pure, unit-tested; the
 * server and the database check the same rules.
 */
import type { OutsideOwnerKind, OwnershipIn, VehicleDetailOut } from "../api/generated";

export type PeriodValues = {
  /** "person:<id>" for a family person, "outside" for anyone else, "" not chosen yet. */
  owner: string;
  outside_name: string;
  outside_kind: OutsideOwnerKind | "";
  from: string;
  to: string;
};

export const EMPTY_PERIOD: PeriodValues = {
  owner: "",
  outside_name: "",
  outside_kind: "",
  from: "",
  to: "",
};

export function periodsOf(vehicle: VehicleDetailOut): PeriodValues[] {
  return vehicle.ownership.map((p) => ({
    owner: p.owner_person ? `person:${p.owner_person.id}` : "outside",
    outside_name: p.outside_owner_name,
    outside_kind: (p.outside_owner_kind as OutsideOwnerKind | "") || "",
    from: p.valid_from ?? "",
    to: p.valid_to ?? "",
  }));
}

export function personOf(row: PeriodValues): number | null {
  return row.owner.startsWith("person:") ? Number(row.owner.slice("person:".length)) : null;
}

/** Problems keyed `periods.<index>.<field>`, plus `periods` for the history as a whole. */
export function validatePeriods(rows: PeriodValues[]): Record<string, string> {
  const errors: Record<string, string> = {};
  if (rows.length === 0) errors.periods = "A vehicle needs an owner.";
  rows.forEach((row, i) => {
    if (!row.owner) errors[`periods.${i}.owner`] = "Choose who owned it.";
    if (row.owner === "outside" && !row.outside_name.trim())
      errors[`periods.${i}.outside_name`] = "Name the owner.";
    if (row.from && row.to && row.to <= row.from)
      errors[`periods.${i}.to`] = "It changed hands before it was owned.";
  });
  rows.slice(1).forEach((row, n) => {
    const previous = rows[n] as PeriodValues;
    const i = n + 1;
    if (!previous.to) errors[`periods.${n}.to`] = "Say when it changed hands.";
    if (!row.from) errors[`periods.${i}.from`] = "Say when this owner got it.";
    if (previous.to && row.from && previous.to !== row.from)
      errors[`periods.${i}.from`] =
        previous.to < row.from
          ? "There's a gap: start the day the previous owner's period ends."
          : "Two owners at once: start the day the previous owner's period ends.";
  });
  return errors;
}

export function toOwnershipPayload(rows: PeriodValues[]): OwnershipIn[] {
  return rows.map((row) => {
    const person = personOf(row);
    return {
      owner_person_id: person,
      outside_owner_name: person === null ? row.outside_name.trim() : "",
      outside_owner_kind: person === null && row.outside_kind ? row.outside_kind : null,
      valid_from: row.from || null,
      valid_to: row.to || null,
    };
  });
}

/** "It changed hands on <day>": the open last period ends that day and a new owner starts. */
export function changeHands(rows: PeriodValues[], day: string): PeriodValues[] {
  const last = rows[rows.length - 1];
  if (!last) return [{ ...EMPTY_PERIOD, from: day }];
  return [...rows.slice(0, -1), { ...last, to: day }, { ...EMPTY_PERIOD, from: day }];
}

/** Today's period (the open one, or the one whose dates hold today), else the last. */
export function currentRow(rows: PeriodValues[], today: string): PeriodValues | undefined {
  return (
    rows.find((r) => (!r.from || r.from <= today) && (!r.to || r.to > today)) ??
    rows[rows.length - 1]
  );
}
