import { Link } from "react-router";
import {
  type TransferOfferOut,
  useAcceptTransfers,
  useDeclineTransfers,
  useListTransfers,
  useWithdrawTransfers,
} from "../api/generated";
import { formatDateRange } from "../lib/time";
import { paths } from "../trips/paths";
import { Button, Section } from "../ui/form";
import { MutationError, QueryState } from "../ui/QueryState";
import { vehiclePaths } from "../vehicles/paths";
import { useInvalidateTransfers } from "./cache";

const STATUS_LABELS: Record<TransferOfferOut["status"], string> = {
  pending: "Waiting for an answer",
  accepted: "Accepted",
  declined: "Declined",
  withdrawn: "Withdrawn",
  expired: "Expired",
};

function offerLabel(o: TransferOfferOut): string {
  if (o.kind === "vehicle") return o.summary.name || "A vehicle";
  return o.summary.title || "A trip";
}

/** Link to what an offer names once the caller can see it: always for the offerer while it's
 * theirs, for the recipient once accepted. */
function OfferTarget({ offer }: { offer: TransferOfferOut }) {
  const label = offerLabel(offer);
  const reachable = offer.incoming ? offer.status === "accepted" : offer.status !== "accepted";
  if (!reachable) return <span className="font-medium">{label}</span>;
  const to =
    offer.kind === "vehicle" ? vehiclePaths.vehicle(offer.object_id) : paths.trip(offer.object_id);
  return (
    <Link to={to} className="font-medium text-blue-700 hover:underline">
      {label}
    </Link>
  );
}

function OfferLine({ offer }: { offer: TransferOfferOut }) {
  const dates =
    offer.kind === "trip" && offer.summary.start_date && offer.summary.end_date
      ? formatDateRange(offer.summary.start_date, offer.summary.end_date)
      : offer.kind === "vehicle"
        ? "Vehicle"
        : "";
  return (
    <div className="min-w-0">
      <OfferTarget offer={offer} />
      <span className="block text-xs text-slate-600">
        {[dates, offer.status === "pending" ? "" : STATUS_LABELS[offer.status]]
          .filter(Boolean)
          .join(" · ")}
      </span>
    </div>
  );
}

/** Offers grouped by batch (a bulk offer is one batch), in the order the server sent them. */
type Batch = [TransferOfferOut, ...TransferOfferOut[]];

function batches(offers: TransferOfferOut[]): Batch[] {
  const groups = new Map<string, Batch>();
  for (const o of offers) {
    const group = groups.get(o.batch);
    if (group) group.push(o);
    else groups.set(o.batch, [o]);
  }
  return [...groups.values()];
}

function expiry(offers: TransferOfferOut[]): string {
  const first = offers.find((o) => o.status === "pending");
  if (!first) return "";
  const until = new Date(first.expires_at).toLocaleDateString();
  return `until ${until}`;
}

/**
 * Offers made to the caller and not yet answered: accept or decline one, or a whole batch at
 * once. Shown on the Transfers page and on the first-login welcome (auth.md §7.3).
 */
export function IncomingOffers({
  offers,
  canReceive,
}: {
  offers: TransferOfferOut[];
  canReceive: boolean;
}) {
  const accept = useAcceptTransfers();
  const decline = useDeclineTransfers();
  const invalidate = useInvalidateTransfers();
  const busy = accept.isPending || decline.isPending;
  const open = offers.filter((o) => o.status === "pending");
  if (open.length === 0) return <p className="text-sm text-slate-600">No offers waiting.</p>;
  const onAccept = (group: TransferOfferOut[]) =>
    accept.mutate(
      { data: { ids: group.map((o) => o.id) } },
      { onSuccess: (result) => void invalidate(result.trips) },
    );
  const onDecline = (group: TransferOfferOut[]) =>
    decline.mutate(
      { data: { ids: group.map((o) => o.id) } },
      { onSuccess: () => void invalidate() },
    );
  return (
    <div className="space-y-3">
      {!canReceive && (
        <p className="text-sm text-slate-600">
          Viewers can't take over trips or vehicles; you can decline these, or ask Adam to make you
          a Member.
        </p>
      )}
      {batches(open).map((group) => (
        <section key={group[0].batch} className="rounded-md border p-3" aria-label="Offer">
          <p className="mb-2 text-sm">
            <strong>{group[0].from_user.display_name || "Someone"}</strong> offers you{" "}
            {group.length === 1 ? "this" : `these ${group.length}`} ({expiry(group)}):
          </p>
          <ul className="space-y-2">
            {group.map((o) => (
              <li key={o.id} className="flex items-start justify-between gap-2">
                <OfferLine offer={o} />
                {group.length > 1 && (
                  <span className="flex shrink-0 gap-1">
                    {o.can_accept && (
                      <Button disabled={busy} onClick={() => onAccept([o])}>
                        Accept
                      </Button>
                    )}
                    {o.can_decline && (
                      <Button disabled={busy} onClick={() => onDecline([o])}>
                        Decline
                      </Button>
                    )}
                  </span>
                )}
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-slate-600">
            Accepting makes you the owner: you edit and share it from then on. Other people's notes,
            photos and legs on it stay theirs.
          </p>
          <div className="mt-2 flex gap-2">
            {group.some((o) => o.can_accept) && (
              <Button variant="primary" disabled={busy} onClick={() => onAccept(group)}>
                {group.length === 1 ? "Accept" : "Accept all"}
              </Button>
            )}
            <Button disabled={busy} onClick={() => onDecline(group)}>
              {group.length === 1 ? "Decline" : "Decline all"}
            </Button>
          </div>
        </section>
      ))}
      <MutationError error={accept.error} what="offer" />
      <MutationError error={decline.error} what="offer" />
    </div>
  );
}

function OutgoingOffers({ offers }: { offers: TransferOfferOut[] }) {
  const withdraw = useWithdrawTransfers();
  const invalidate = useInvalidateTransfers();
  if (offers.length === 0)
    return <p className="text-sm text-slate-600">You haven't offered anything.</p>;
  return (
    <div className="space-y-3">
      {batches(offers).map((group) => {
        const open = group.filter((o) => o.can_withdraw);
        return (
          <section key={group[0].batch} className="rounded-md border p-3" aria-label="Your offer">
            <p className="mb-2 text-sm">
              To <strong>{group[0].to_user.display_name || "someone"}</strong>
              {open.length > 0 && ` (${expiry(group)})`}:
            </p>
            <ul className="space-y-2">
              {group.map((o) => (
                <li key={o.id} className="flex items-start justify-between gap-2">
                  <OfferLine offer={o} />
                  {o.can_withdraw && group.length > 1 && (
                    <Button
                      disabled={withdraw.isPending}
                      onClick={() =>
                        withdraw.mutate(
                          { data: { ids: [o.id] } },
                          { onSuccess: () => void invalidate() },
                        )
                      }
                    >
                      Withdraw
                    </Button>
                  )}
                </li>
              ))}
            </ul>
            {open.length > 0 && (
              <div className="mt-2">
                <Button
                  disabled={withdraw.isPending}
                  onClick={() =>
                    withdraw.mutate(
                      { data: { ids: open.map((o) => o.id) } },
                      { onSuccess: () => void invalidate() },
                    )
                  }
                >
                  {open.length === 1 ? "Withdraw" : "Withdraw all"}
                </Button>
              </div>
            )}
          </section>
        );
      })}
      <MutationError error={withdraw.error} what="offer" />
    </div>
  );
}

/** Transfers (item 35, D-360): offers of trips and vehicles made to and by the caller. Offers
 * are made from a trip page, the trip list's selection, or a vehicle page. */
export function TransfersPage() {
  const query = useListTransfers();
  return (
    <div className="p-4">
      <h2 className="mb-1 text-xl font-semibold">Transfers</h2>
      <p className="mb-4 text-sm text-slate-600">
        Hand a trip or a vehicle to someone else in the family. Offer one from its page, or several
        from the trip list (select them, then Offer). Nothing changes hands until they accept.
      </p>
      <QueryState query={query} what="transfers">
        {(data) => {
          const answered = data.incoming.filter((o) => o.status !== "pending");
          return (
            <>
              <Section title="Offered to you">
                <IncomingOffers offers={data.incoming} canReceive={data.can_receive} />
                {answered.length > 0 && (
                  <details className="mt-3 text-sm">
                    <summary className="cursor-pointer text-slate-700">Earlier offers</summary>
                    <ul className="mt-2 space-y-2">
                      {answered.map((o) => (
                        <li key={o.id}>
                          <OfferLine offer={o} />
                          <span className="text-xs text-slate-600">
                            from {o.from_user.display_name || "someone"}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
              </Section>
              <Section title="Offered by you">
                <OutgoingOffers offers={data.outgoing} />
              </Section>
            </>
          );
        }}
      </QueryState>
    </div>
  );
}
