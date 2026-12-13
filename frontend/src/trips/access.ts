/** What the trip page says about the caller's permissions block (`TripOut.access`, built by
 * `policy.trip_access` on the server, D-300). The page shows exactly the controls the block
 * allows; this explains the ones it leaves out, so nobody wonders where "+ Note" went. */
import type { TripOut } from "../api/generated";

export function readOnlyMessage(
  trip: Pick<TripOut, "access" | "is_owner" | "owner">,
): string | null {
  const { access } = trip;
  if (access.contribute || access.read_only === null) return null;
  if (access.read_only === "viewer") {
    return trip.is_owner
      ? "You made this trip, but Viewers can't change trips, even their own. It stays as it is until you're a Member again or you offer it to someone who takes it over (Offer…)."
      : "You can read this trip. Viewers don't add notes, photos, legs or tags.";
  }
  if (access.edit) {
    return "You weren't on this trip. As the Admin you can edit its details; notes, photos, own legs and tags come from the people who went.";
  }
  return `You weren't on this trip, so you can't add notes, photos, legs or tags. If you were, ask ${trip.owner.display_name} to add you to Who went.`;
}
