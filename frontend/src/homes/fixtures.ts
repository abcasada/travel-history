/** Synthetic home periods for tests (made-up places; no real homes). */
import type { HomePeriodOut } from "../api/generated";

export function makePeriod(overrides: Partial<HomePeriodOut> = {}): HomePeriodOut {
  return {
    id: 1,
    person_id: 7,
    lon: -97.33,
    lat: 37.69,
    address: "",
    label: "",
    near: "near Synthetic Town, KS, US",
    valid_from: "2010-01-01",
    valid_to: "2015-12-31",
    from_precision: "year",
    to_precision: "year",
    kind: "home",
    status: "confirmed",
    source: "manual",
    overlap_allowed: false,
    shared_with_family: false,
    evidence: {},
    editable: true,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    ...overrides,
  };
}

export const PEOPLE = [
  {
    id: 7,
    display_name: "Synthetic Member",
    visibility: "family",
    is_me: true,
    has_account: true,
    can_edit: true,
    manages: true,
  },
  {
    id: 8,
    display_name: "Synthetic Kid",
    visibility: "private",
    is_me: false,
    has_account: false,
    can_edit: true,
    manages: true,
  },
];
