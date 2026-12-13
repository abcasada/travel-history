import { useId, useState } from "react";
import { Link } from "react-router";
import { useListTransferRecipients, useOfferTransfer } from "../api/generated";
import { Button, inputClass } from "../ui/form";
import { MutationError } from "../ui/QueryState";
import { useInvalidateTransfers } from "./cache";
import { transfersPath } from "./paths";

export type OfferItem = { id: number; label: string };

/**
 * Offer trips and/or vehicles to another account (item 35, D-360): pick who, read what changes,
 * offer. The recipient decides on their Transfers page; nothing changes hands until they accept.
 * Used on a trip page (one trip), the trip list's bulk bar (many) and a vehicle page.
 */
export function OfferForm({
  trips = [],
  vehicles = [],
  frozen = false,
  onClose,
}: {
  trips?: OfferItem[];
  vehicles?: OfferItem[];
  /** The caller is a Viewer: their trips are frozen until someone takes them (D-300). */
  frozen?: boolean;
  onClose: () => void;
}) {
  const id = useId();
  const recipients = useListTransferRecipients();
  const offer = useOfferTransfer();
  const invalidate = useInvalidateTransfers();
  const [toUser, setToUser] = useState<number | "">("");
  const chosen = recipients.data?.find((r) => r.id === toUser);
  const count = trips.length + vehicles.length;
  const what = [
    trips.length ? `${trips.length} trip${trips.length === 1 ? "" : "s"}` : "",
    vehicles.length ? `${vehicles.length} vehicle${vehicles.length === 1 ? "" : "s"}` : "",
  ]
    .filter(Boolean)
    .join(" and ");

  if (offer.isSuccess && chosen) {
    return (
      <div className="rounded-md border bg-slate-50 p-3 text-sm" role="status">
        <p>
          Offered {what} to <strong>{chosen.display_name}</strong>. Nothing changes until they
          accept; you can withdraw the offer on <Link to={transfersPath}>Transfers</Link>.
        </p>
        <div className="mt-2">
          <Button onClick={onClose}>Close</Button>
        </div>
      </div>
    );
  }

  const submit = () => {
    if (toUser === "") return;
    offer.mutate(
      {
        data: {
          to_user: toUser,
          trips: trips.map((t) => t.id),
          vehicles: vehicles.map((v) => v.id),
        },
      },
      { onSuccess: () => void invalidate() },
    );
  };

  return (
    <form
      className="space-y-2 rounded-md border bg-slate-50 p-3 text-sm"
      aria-label="Offer to someone"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      <p className="font-medium">
        Offer {count === 1 ? `“${(trips[0] ?? vehicles[0])?.label ?? ""}”` : what} to someone
      </p>
      {frozen && (
        <p>
          As a Viewer you can't change {trips.length === 1 ? "this trip" : "these trips"}; they stay
          as they are until someone takes them over.
        </p>
      )}
      <label className="block" htmlFor={`${id}-to`}>
        <span className="mb-0.5 block font-medium text-slate-700">Who</span>
        <select
          id={`${id}-to`}
          className={inputClass}
          value={toUser}
          onChange={(e) => setToUser(e.target.value ? Number(e.target.value) : "")}
          disabled={recipients.isPending}
        >
          <option value="">Choose someone…</option>
          {recipients.data?.map((r) => (
            <option key={r.id} value={r.id}>
              {r.display_name || `Account ${r.id}`}
            </option>
          ))}
        </select>
      </label>
      {recipients.data?.length === 0 && (
        <p className="text-slate-600">
          Nobody can receive it yet: only Admins and Members (not Viewers) can.
        </p>
      )}
      <ul className="list-disc space-y-1 pl-5 text-slate-700">
        {trips.length > 0 && (
          <li>
            When they accept, they own {trips.length === 1 ? "the trip" : "the trips"}: they edit,
            share and delete {trips.length === 1 ? "it" : "them"}. Everyone's notes, photos and legs
            stay theirs, and routes aren't changed.
          </li>
        )}
        {trips.length > 0 && (
          <li>
            You keep seeing a trip only if you're on it or it's shared with the family. Your private
            trip notes go with it.
          </li>
        )}
        {vehicles.length > 0 && (
          <li>
            They manage {vehicles.length === 1 ? "the vehicle" : "the vehicles"} from then on; if
            you're recorded as the owner today, they become the owner from the day they accept.
          </li>
        )}
        <li>The offer lasts 30 days; you can withdraw it until they answer.</li>
      </ul>
      <MutationError error={offer.error} what="offer" />
      <div className="flex gap-2">
        <Button type="submit" variant="primary" disabled={toUser === "" || offer.isPending}>
          Offer
        </Button>
        <Button onClick={onClose}>Cancel</Button>
      </div>
    </form>
  );
}
