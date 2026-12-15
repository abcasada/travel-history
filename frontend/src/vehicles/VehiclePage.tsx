/**
 * `/vehicles/:id` (item 23, D-240): what it is, who owned it when, its trips, and, for whoever
 * may change it, the ownership history editor, merging a duplicate into it, and deleting it
 * while no leg uses it. Plate and VIN show only to its managing user.
 */
import { useState } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router";
import { fieldErrors } from "../api/errors";
import {
  type OutsideOwnerKind,
  useDeleteVehicle,
  useGetVehicle,
  useListPersons,
  useListVehicles,
  useMergeVehicles,
  useReplaceVehicleOwnership,
  type VehicleDetailOut,
} from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { changed, useUnsavedInput } from "../auth/unsaved";
import { formatDate } from "../lib/time";
import { personLabel } from "../people/label";
import { OfferForm } from "../transfers/OfferForm";
import { Button, inputClass, Section } from "../ui/form";
import { MutationError, QueryState } from "../ui/QueryState";
import { useInvalidateVehicles } from "./cache";
import { OUTSIDE_KIND_LABELS, vehicleDescription } from "./labels";
import {
  changeHands,
  currentRow,
  EMPTY_PERIOD,
  type PeriodValues,
  periodsOf,
  personOf,
  toOwnershipPayload,
  validatePeriods,
} from "./ownership";
import { vehiclePaths } from "./paths";

/** The `:vehicleId` of the URL; 0 (never an id) when it isn't a positive integer. */
export function useVehicleId(): number {
  const { vehicleId } = useParams();
  const id = Number(vehicleId);
  return Number.isInteger(id) && id > 0 ? id : 0;
}

export function VehiclePage() {
  const vehicleId = useVehicleId();
  const vehicle = useGetVehicle(vehicleId, { query: { enabled: vehicleId > 0 } });
  if (!vehicleId) return <p className="p-4 text-sm">This vehicle doesn't exist.</p>;
  return (
    <QueryState query={vehicle} what="vehicle">
      {(v) =>
        v.merged_into ? (
          <Navigate to={vehiclePaths.vehicle(v.merged_into)} replace />
        ) : (
          <VehicleDetail vehicle={v} />
        )
      }
    </QueryState>
  );
}

function period(from: string | null, to: string | null): string {
  if (!from && !to) return "all along";
  if (!from) return `until ${formatDate(to as string)}`;
  if (!to) return `since ${formatDate(from)}`;
  return `${formatDate(from)} – ${formatDate(to)}`;
}

function VehicleDetail({ vehicle }: { vehicle: VehicleDetailOut }) {
  const navigate = useNavigate();
  const invalidate = useInvalidateVehicles();
  const remove = useDeleteVehicle();
  const [editingOwners, setEditingOwners] = useState(false);
  const [offering, setOffering] = useState(false);
  const description = vehicleDescription(vehicle);
  return (
    <div className="p-4">
      <p className="mb-1 text-sm">
        <Link to={vehiclePaths.list} className="text-blue-700 hover:underline">
          ← Vehicles
        </Link>
      </p>
      <div className="mb-1 flex items-baseline justify-between gap-2">
        <h2 className="text-lg font-semibold">{vehicle.label}</h2>
        <span className="flex shrink-0 gap-3 text-sm">
          {vehicle.can_edit && (
            <Link to={vehiclePaths.edit(vehicle.id)} className="text-blue-700 hover:underline">
              Edit
            </Link>
          )}
          {vehicle.manages && (
            <Button variant="link" onClick={() => setOffering(!offering)}>
              Offer…
            </Button>
          )}
          {vehicle.can_delete && (
            <Button
              variant="link"
              disabled={remove.isPending}
              onClick={() => {
                if (!window.confirm(`Delete ${vehicle.label}?`)) return;
                remove.mutate(
                  { vehicleId: vehicle.id },
                  {
                    onSuccess: async () => {
                      await invalidate();
                      navigate(vehiclePaths.list);
                    },
                  },
                );
              }}
            >
              Delete
            </Button>
          )}
        </span>
      </div>
      {description && <p className="text-sm text-slate-700">{description}</p>}
      <p className="mb-3 text-xs text-slate-500">
        {vehicle.is_rental && "Rental · "}
        {vehicle.hidden ? "Hidden from the family" : "The family sees it"}
      </p>
      <MutationError error={remove.error} what="vehicle" />
      {offering && (
        <div className="mb-3">
          <OfferForm
            vehicles={[{ id: vehicle.id, label: vehicle.label }]}
            onClose={() => setOffering(false)}
          />
        </div>
      )}
      {vehicle.manages && (vehicle.plate || vehicle.vin) && (
        <p className="mb-3 text-sm">
          {vehicle.plate && <>Plate {vehicle.plate}</>}
          {vehicle.plate && vehicle.vin && " · "}
          {vehicle.vin && <>VIN {vehicle.vin}</>}
          <span className="text-xs text-slate-500"> (only you see these)</span>
        </p>
      )}
      <p className="mb-4 text-sm">
        <Link to={vehiclePaths.trips(vehicle.id)} className="text-blue-700 hover:underline">
          Trips in this vehicle
        </Link>
      </p>
      <Section
        title="Owners"
        actions={
          vehicle.can_edit &&
          !editingOwners && <Button onClick={() => setEditingOwners(true)}>Change owners</Button>
        }
      >
        {editingOwners ? (
          <OwnershipEditor vehicle={vehicle} onDone={() => setEditingOwners(false)} />
        ) : (
          <ol className="space-y-1 text-sm" aria-label="Ownership history">
            {vehicle.ownership.map((p) => (
              <li key={`${p.valid_from}-${p.valid_to}`}>
                <span className="font-medium">
                  {p.owner_person ? personLabel(p.owner_person) : p.outside_owner_name}
                </span>
                {p.outside_owner_kind && (
                  <span className="text-slate-500">
                    {" "}
                    ({OUTSIDE_KIND_LABELS[p.outside_owner_kind as OutsideOwnerKind]})
                  </span>
                )}{" "}
                <span className="text-slate-600">{period(p.valid_from, p.valid_to)}</span>
              </li>
            ))}
          </ol>
        )}
      </Section>
      {vehicle.can_edit && <MergePanel vehicle={vehicle} />}
    </div>
  );
}

/** The whole history, saved at once: exactly one owner at any time. */
function OwnershipEditor({ vehicle, onDone }: { vehicle: VehicleDetailOut; onDone: () => void }) {
  const me = useMe();
  const persons = useListPersons();
  const [loaded] = useState(() => periodsOf(vehicle));
  const [rows, setRows] = useState(loaded);
  const [changeDay, setChangeDay] = useState("");
  useUnsavedInput(changed(rows, loaded));
  const [shown, setShown] = useState<Record<string, string>>({});
  const save = useReplaceVehicleOwnership();
  const invalidate = useInvalidateVehicles();
  const errors = { ...fieldErrors(save.error), ...shown };
  const setRow = (index: number, change: Partial<PeriodValues>) =>
    setRows((all) => all.map((r, i) => (i === index ? { ...r, ...change } : r)));

  // A family member with an account becomes today's owner only by accepting an offer (D-360),
  // so the editor refuses that change and points to "Offer…" instead.
  const today = new Date().toISOString().slice(0, 10);
  const nowOwner = personOf(currentRow(rows, today) ?? EMPTY_PERIOD);
  const wasOwner = personOf(currentRow(loaded, today) ?? EMPTY_PERIOD);
  const handedTo = (persons.data ?? []).find(
    (p) => p.id === nowOwner && p.id !== wasOwner && p.has_account && p.id !== me.person_id,
  );

  const submit = () => {
    const problems = validatePeriods(rows);
    setShown(problems);
    if (Object.keys(problems).length || handedTo) return;
    save.mutate(
      { vehicleId: vehicle.id, data: { periods: toOwnershipPayload(rows) } },
      {
        onSuccess: async () => {
          await invalidate([vehicle.id]);
          onDone();
        },
      },
    );
  };

  return (
    <fieldset className="rounded border bg-slate-50 p-3" aria-label="Edit owners">
      <ol className="space-y-2">
        {rows.map((row, i) => {
          const at = (field: string) => errors[`periods.${i}.${field}`];
          return (
            // biome-ignore lint/suspicious/noArrayIndexKey: rows have no identity until saved
            <li key={i} className="grid grid-cols-2 gap-2 text-sm sm:grid-cols-4">
              <label className="flex flex-col">
                <span className="text-xs text-slate-600">Owner {i + 1}</span>
                <select
                  aria-label={`Owner ${i + 1}`}
                  className={inputClass}
                  value={row.owner}
                  onChange={(e) => setRow(i, { owner: e.target.value })}
                >
                  <option value="">Choose…</option>
                  {(persons.data ?? []).map((p) => (
                    <option key={p.id} value={`person:${p.id}`}>
                      {personLabel(p)}
                    </option>
                  ))}
                  <option value="outside">Someone outside the family</option>
                </select>
                {at("owner") && <span className="text-xs text-red-700">{at("owner")}</span>}
              </label>
              {row.owner === "outside" ? (
                <label className="flex flex-col">
                  <span className="text-xs text-slate-600">Name</span>
                  <input
                    aria-label={`Owner ${i + 1} name`}
                    className={inputClass}
                    maxLength={150}
                    value={row.outside_name}
                    onChange={(e) => setRow(i, { outside_name: e.target.value })}
                  />
                  <select
                    aria-label={`Owner ${i + 1} kind`}
                    className={`${inputClass} mt-1`}
                    value={row.outside_kind}
                    onChange={(e) =>
                      setRow(i, { outside_kind: e.target.value as OutsideOwnerKind | "" })
                    }
                  >
                    <option value="">Kind not recorded</option>
                    {(Object.keys(OUTSIDE_KIND_LABELS) as OutsideOwnerKind[]).map((k) => (
                      <option key={k} value={k}>
                        {OUTSIDE_KIND_LABELS[k]}
                      </option>
                    ))}
                  </select>
                  {at("outside_name") && (
                    <span className="text-xs text-red-700">{at("outside_name")}</span>
                  )}
                </label>
              ) : (
                <span />
              )}
              <label className="flex flex-col">
                <span className="text-xs text-slate-600">From</span>
                <input
                  type="date"
                  aria-label={`Owner ${i + 1} from`}
                  className={inputClass}
                  value={row.from}
                  onChange={(e) => setRow(i, { from: e.target.value })}
                />
                {at("from") && <span className="text-xs text-red-700">{at("from")}</span>}
              </label>
              <label className="flex flex-col">
                <span className="text-xs text-slate-600">Changed hands on</span>
                <input
                  type="date"
                  aria-label={`Owner ${i + 1} until`}
                  className={inputClass}
                  value={row.to}
                  onChange={(e) => setRow(i, { to: e.target.value })}
                />
                {at("to") && <span className="text-xs text-red-700">{at("to")}</span>}
                {rows.length > 1 && (
                  <Button
                    variant="link"
                    aria-label={`Remove owner ${i + 1}`}
                    onClick={() => setRows((all) => all.filter((_, j) => j !== i))}
                  >
                    Remove
                  </Button>
                )}
              </label>
            </li>
          );
        })}
      </ol>
      {errors.periods && <p className="text-sm text-red-700">{errors.periods}</p>}
      <div className="mt-2 flex flex-wrap items-end gap-2 text-sm">
        <label className="flex flex-col">
          <span className="text-xs text-slate-600">It changed hands on</span>
          <input
            type="date"
            aria-label="It changed hands on"
            className={inputClass}
            value={changeDay}
            onChange={(e) => setChangeDay(e.target.value)}
          />
        </label>
        <Button
          disabled={!changeDay}
          onClick={() => {
            setRows((all) => changeHands(all, changeDay));
            setChangeDay("");
          }}
        >
          + New owner
        </Button>
      </div>
      {handedTo && (
        <p className="mt-2 text-sm text-amber-800">
          {handedTo.display_name} has an account, so they become today's owner by accepting an
          offer: cancel, then use Offer… on this page. You can still record them as an earlier
          owner.
        </p>
      )}
      <MutationError
        error={Object.keys(fieldErrors(save.error)).length ? null : save.error}
        what="owners"
      />
      <div className="mt-2 flex gap-2">
        <Button variant="primary" disabled={save.isPending} onClick={submit}>
          Save owners
        </Button>
        <Button onClick={onDone}>Cancel</Button>
      </div>
    </fieldset>
  );
}

/** Fold a duplicate into this vehicle: its legs (on anyone's trip) and its distance move here. */
function MergePanel({ vehicle }: { vehicle: VehicleDetailOut }) {
  const vehicles = useListVehicles();
  const merge = useMergeVehicles();
  const invalidate = useInvalidateVehicles();
  const [source, setSource] = useState("");
  const [useSource, setUseSource] = useState(false);
  const others = (vehicles.data ?? []).filter((v) => v.can_edit && v.id !== vehicle.id);
  if (others.length === 0) return null;
  const chosen = others.find((v) => String(v.id) === source);
  return (
    <Section title="Merge a duplicate">
      <p className="mb-2 text-sm text-slate-600">
        The same vehicle added twice? Merge the copy into this one: every leg that names it moves
        here, and the copy disappears from the list.
      </p>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <select
          aria-label="Duplicate to merge"
          className={`${inputClass} max-w-64`}
          value={source}
          onChange={(e) => setSource(e.target.value)}
        >
          <option value="">Choose the duplicate…</option>
          {others.map((v) => (
            <option key={v.id} value={String(v.id)}>
              {v.label}
            </option>
          ))}
        </select>
        <label className="flex items-center gap-1">
          <input
            type="checkbox"
            checked={useSource}
            onChange={(e) => setUseSource(e.target.checked)}
          />
          Keep the duplicate's owners instead
        </label>
        <Button
          variant="danger"
          disabled={!chosen || merge.isPending}
          onClick={() => {
            if (!chosen) return;
            if (
              !window.confirm(
                `Merge ${chosen.label} into ${vehicle.label}? This can't be undone here.`,
              )
            )
              return;
            merge.mutate(
              {
                data: {
                  source_id: chosen.id,
                  target_id: vehicle.id,
                  use_source_ownership: useSource,
                },
              },
              {
                onSuccess: async () => {
                  setSource("");
                  await invalidate([vehicle.id, chosen.id]);
                },
              },
            );
          }}
        >
          Merge
        </Button>
      </div>
      <MutationError error={merge.error} what="merge" />
    </Section>
  );
}
