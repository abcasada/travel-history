import { useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { useListReassignOwners, useReassignTrips } from "../api/generated";
import { invalidateTrips } from "../trips/cache";
import { Button, inputClass } from "../ui/form";
import { MutationError } from "../ui/QueryState";
import { invalidateTransfers } from "./cache";
import type { OfferItem } from "./OfferForm";

const ROLE_LABELS: Record<string, string> = { admin: "Admin", member: "Member" };

function trips(n: number): string {
  return n === 1 ? "1 trip" : `${n.toLocaleString()} trips`;
}

/**
 * The Admin changes trips' owner at once, without an offer (item 47, D-500): one trip from its
 * page, many from the trip list's bulk bar. Only active Admins and Members can own trips. What
 * happens is what an accepted offer does; the form says so before anything moves.
 */
export function ReassignForm({
  trips: items,
  onClose,
}: {
  trips: OfferItem[];
  onClose: () => void;
}) {
  const id = useId();
  const client = useQueryClient();
  const owners = useListReassignOwners();
  const reassign = useReassignTrips();
  const [toUser, setToUser] = useState<number | "">("");
  const count = items.length;

  if (reassign.isSuccess) {
    const result = reassign.data;
    return (
      <div className="rounded-md border bg-slate-50 p-3 text-sm" role="status">
        <p>
          {result.trips.length > 0
            ? `${trips(result.trips.length)} now ${result.trips.length === 1 ? "belongs" : "belong"} to `
            : "Nothing moved: "}
          <strong>{result.to_user.display_name || `Account ${result.to_user.id}`}</strong>
          {result.trips.length === 0 && " already owns them"}.
          {result.trips.length > 0 &&
            result.unchanged.length > 0 &&
            ` ${trips(result.unchanged.length)} already did.`}
        </p>
        <div className="mt-2">
          <Button onClick={onClose}>Close</Button>
        </div>
      </div>
    );
  }

  const submit = () => {
    if (toUser === "") return;
    const ids = items.map((t) => t.id);
    reassign.mutate(
      { data: { trips: ids, to_user: toUser } },
      {
        onSuccess: () =>
          void Promise.all([invalidateTrips(client, ids), invalidateTransfers(client, ids)]),
      },
    );
  };

  return (
    <form
      className="space-y-2 rounded-md border bg-slate-50 p-3 text-sm"
      aria-label="Change owner"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      <p className="font-medium">
        Change the owner of {count === 1 ? `“${items[0]?.label ?? ""}”` : trips(count)}
      </p>
      <label className="block" htmlFor={`${id}-to`}>
        <span className="mb-0.5 block font-medium text-slate-700">New owner</span>
        <select
          id={`${id}-to`}
          className={inputClass}
          value={toUser}
          onChange={(e) => setToUser(e.target.value ? Number(e.target.value) : "")}
          disabled={owners.isPending}
        >
          <option value="">Choose an account…</option>
          {owners.data?.map((o) => (
            <option key={o.id} value={o.id}>
              {o.display_name || `Account ${o.id}`} ({ROLE_LABELS[o.role] ?? o.role}
              {o.is_me ? ", me" : ""})
            </option>
          ))}
        </select>
      </label>
      <ul className="list-disc space-y-1 pl-5 text-slate-700">
        <li>
          It happens now, without an offer to accept. They edit, share and delete{" "}
          {count === 1 ? "it" : "them"} from then on; everyone's notes, photos and legs stay theirs,
          and routes aren't changed.
        </li>
        <li>
          The previous owner keeps seeing a trip only if they're on it or it's shared with the
          family. A public page is taken down and its sharing choices cleared.
        </li>
        <li>Only Admins and Members can own trips (Viewers can't).</li>
      </ul>
      <MutationError error={owners.error ?? reassign.error} what="owner change" />
      <div className="flex gap-2">
        <Button type="submit" variant="primary" disabled={toUser === "" || reassign.isPending}>
          Change owner
        </Button>
        <Button onClick={onClose}>Cancel</Button>
      </div>
    </form>
  );
}
