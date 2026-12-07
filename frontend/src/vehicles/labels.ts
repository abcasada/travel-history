import type { OutsideOwnerKind, VehicleOut } from "../api/generated";

export const OUTSIDE_KIND_LABELS: Record<OutsideOwnerKind, string> = {
  rental: "Rental company",
  friend: "Friend",
  employer: "Employer fleet",
  dealer: "Dealer",
  other: "Other",
};

/** "2015 Synthetic Wagon, blue" under the vehicle's name, when it adds something. */
export function vehicleDescription(
  v: Pick<VehicleOut, "year" | "make" | "model" | "trim" | "color" | "nickname">,
): string {
  const name = [v.year, v.make, v.model, v.trim].filter(Boolean).join(" ");
  const parts = [v.nickname ? name : "", v.color].filter(Boolean);
  return parts.join(", ");
}
