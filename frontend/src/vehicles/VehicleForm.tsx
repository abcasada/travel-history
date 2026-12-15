/**
 * `/vehicles/new` and `/vehicles/:id/edit` (item 23, D-240). A new vehicle is first checked
 * against the family's: "Is it this one?" lists visible vehicles that look the same and, given
 * the plate's last characters, says only whether each one's plate ends that way (never what it
 * is; 20 guesses a day).
 */
import { type FormEvent, useState } from "react";
import { Link, useNavigate } from "react-router";
import { fieldErrors } from "../api/errors";
import {
  type MatchVehiclesParams,
  type OutsideOwnerKind,
  useCreateVehicle,
  useGetVehicle,
  useListPersons,
  useMatchVehicles,
  useUpdateVehicle,
  type VehicleDetailOut,
  type VehicleIn,
  type VehiclePatchIn,
} from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { changed, useUnsavedInput } from "../auth/unsaved";
import { personLabel } from "../people/label";
import { Button, Field, inputClass } from "../ui/form";
import { MutationError, QueryState } from "../ui/QueryState";
import { useInvalidateVehicles } from "./cache";
import { OUTSIDE_KIND_LABELS, vehicleDescription } from "./labels";
import { vehiclePaths } from "./paths";
import { useVehicleId } from "./VehiclePage";

export type VehicleValues = {
  nickname: string;
  year: string;
  make: string;
  model: string;
  trim: string;
  color: string;
  hidden: boolean;
  plate: string;
  vin: string;
};

export function initialVehicle(v?: VehicleDetailOut): VehicleValues {
  return {
    nickname: v?.nickname ?? "",
    year: v?.year ? String(v.year) : "",
    make: v?.make ?? "",
    model: v?.model ?? "",
    trim: v?.trim ?? "",
    color: v?.color ?? "",
    hidden: v?.hidden ?? false,
    plate: v?.plate ?? "",
    vin: v?.vin ?? "",
  };
}

export function validateVehicle(v: VehicleValues): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!(v.nickname.trim() || v.make.trim() || v.model.trim()))
    errors.nickname = "Give it a nickname, or a make or model.";
  if (v.year && !/^\d{4}$/.test(v.year.trim())) errors.year = "A four-digit year.";
  return errors;
}

function fields(v: VehicleValues) {
  return {
    nickname: v.nickname.trim(),
    year: v.year.trim() ? Number(v.year.trim()) : null,
    make: v.make.trim(),
    model: v.model.trim(),
    trim: v.trim.trim(),
    color: v.color.trim(),
    hidden: v.hidden,
  };
}

/** Only what changed, so an edit never touches the rest (plate and VIN only for the manager). */
export function toVehiclePatch(v: VehicleValues, loaded: VehicleValues): VehiclePatchIn {
  const now = { ...fields(v), plate: v.plate.trim(), vin: v.vin.trim() };
  const before = { ...fields(loaded), plate: loaded.plate.trim(), vin: loaded.vin.trim() };
  const patch: Record<string, unknown> = {};
  for (const key of Object.keys(now) as (keyof typeof now)[]) {
    if (now[key] !== before[key]) patch[key] = now[key];
  }
  return patch as VehiclePatchIn;
}

type OwnerValues = { owner: string; name: string; kind: OutsideOwnerKind | ""; since: string };

export function toVehicleIn(v: VehicleValues, owner: OwnerValues): VehicleIn {
  const person = owner.owner.startsWith("person:") ? Number(owner.owner.slice(7)) : null;
  return {
    ...fields(v),
    plate: v.plate.trim(),
    vin: v.vin.trim(),
    ownership: [
      {
        owner_person_id: person,
        outside_owner_name: person === null ? owner.name.trim() : "",
        outside_owner_kind: person === null && owner.kind ? owner.kind : null,
        valid_from: owner.since || null,
        valid_to: null,
      },
    ],
  };
}

export function VehicleNewPage() {
  return <VehicleForm />;
}

export function VehicleEditPage() {
  const vehicleId = useVehicleId();
  const vehicle = useGetVehicle(vehicleId);
  return (
    <QueryState query={vehicle} what="vehicle">
      {(v) =>
        v.can_edit ? (
          <VehicleForm vehicle={v} />
        ) : (
          <div className="p-4 text-sm">
            <p className="mb-2">You can't edit this vehicle.</p>
            <Link to={vehiclePaths.vehicle(v.id)} className="text-blue-700 hover:underline">
              Back to {v.label}
            </Link>
          </div>
        )
      }
    </QueryState>
  );
}

function VehicleForm({ vehicle }: { vehicle?: VehicleDetailOut }) {
  const me = useMe();
  const navigate = useNavigate();
  const [loaded] = useState(() => initialVehicle(vehicle));
  const [values, setValues] = useState(loaded);
  const [owner, setOwner] = useState<OwnerValues>({
    owner: me.person_id ? `person:${me.person_id}` : "",
    name: "",
    kind: "",
    since: "",
  });
  useUnsavedInput(changed(values, loaded));
  const [shown, setShown] = useState<Record<string, string>>({});
  const create = useCreateVehicle();
  const update = useUpdateVehicle();
  const mutation = vehicle ? update : create;
  const invalidate = useInvalidateVehicles();
  const errors = { ...fieldErrors(mutation.error), ...shown };
  const set = (change: Partial<VehicleValues>) => setValues((v) => ({ ...v, ...change }));
  const showPrivate = !vehicle || vehicle.manages;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const problems = validateVehicle(values);
    if (!vehicle && !owner.owner) problems.ownership = "Choose who owns it.";
    if (!vehicle && owner.owner === "outside" && !owner.name.trim())
      problems.ownership = "Name the owner.";
    setShown(problems);
    if (Object.keys(problems).length) return;
    if (vehicle) {
      update.mutate(
        { vehicleId: vehicle.id, data: toVehiclePatch(values, loaded) },
        {
          onSuccess: async () => {
            await invalidate([vehicle.id]);
            navigate(vehiclePaths.vehicle(vehicle.id));
          },
        },
      );
    } else {
      create.mutate(
        { data: toVehicleIn(values, owner) },
        {
          onSuccess: async (created) => {
            await invalidate([created.id]);
            navigate(vehiclePaths.vehicle(created.id));
          },
        },
      );
    }
  };

  const text = (key: keyof VehicleValues, label: string, max: number, hint?: string) => (
    <Field label={label} htmlFor={`vehicle-${key}`} error={errors[key]} hint={hint}>
      <input
        id={`vehicle-${key}`}
        className={inputClass}
        maxLength={max}
        value={values[key] as string}
        onChange={(e) => set({ [key]: e.target.value })}
      />
    </Field>
  );

  return (
    <div className="p-4">
      <h2 className="mb-3 text-lg font-semibold">
        {vehicle ? `Edit ${vehicle.label}` : "New vehicle"}
      </h2>
      <form noValidate onSubmit={submit} aria-label={vehicle ? "Edit vehicle" : "New vehicle"}>
        {text("nickname", "Nickname", 100, "What the family calls it, e.g. “the blue wagon”.")}
        <div className="grid grid-cols-2 gap-3">
          {text("year", "Year", 4)}
          {text("make", "Make", 64)}
          {text("model", "Model", 64)}
          {text("trim", "Trim", 64)}
          {text("color", "Color", 32)}
        </div>
        {showPrivate && (
          <div className="grid grid-cols-2 gap-3">
            {text("plate", "Plate", 16, "Only you see it (or whoever owns it later).")}
            {text("vin", "VIN", 17)}
          </div>
        )}
        <label className="mb-3 flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={values.hidden}
            onChange={(e) => set({ hidden: e.target.checked })}
          />
          Hide it from the family (its legs show no vehicle to them)
        </label>
        {!vehicle && <OwnerFields owner={owner} onChange={setOwner} error={errors.ownership} />}
        {!vehicle && <IsItThisOne values={values} />}
        <MutationError
          error={Object.keys(fieldErrors(mutation.error)).length ? null : mutation.error}
          what="vehicle"
        />
        <div className="flex gap-2">
          <Button type="submit" variant="primary" disabled={mutation.isPending}>
            {vehicle ? "Save vehicle" : "Add vehicle"}
          </Button>
          <Link
            to={vehicle ? vehiclePaths.vehicle(vehicle.id) : vehiclePaths.list}
            className="rounded-md border px-3 py-1.5 text-sm hover:bg-slate-100"
          >
            Cancel
          </Link>
        </div>
      </form>
    </div>
  );
}

function OwnerFields({
  owner,
  onChange,
  error,
}: {
  owner: OwnerValues;
  onChange: (o: OwnerValues) => void;
  error?: string;
}) {
  const persons = useListPersons();
  const set = (change: Partial<OwnerValues>) => onChange({ ...owner, ...change });
  return (
    <fieldset className="mb-3 rounded border p-2">
      <legend className="px-1 text-sm font-medium">Owner today</legend>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Owned by" htmlFor="vehicle-owner" error={error}>
          <select
            id="vehicle-owner"
            className={inputClass}
            value={owner.owner}
            onChange={(e) => set({ owner: e.target.value })}
          >
            <option value="">Choose…</option>
            {(persons.data ?? []).map((p) => (
              <option key={p.id} value={`person:${p.id}`}>
                {personLabel(p)}
                {p.is_me ? " (me)" : ""}
              </option>
            ))}
            <option value="outside">Someone outside the family</option>
          </select>
        </Field>
        <Field label="Owned since" htmlFor="vehicle-since" hint="Leave empty if you don't know.">
          <input
            id="vehicle-since"
            type="date"
            className={inputClass}
            value={owner.since}
            onChange={(e) => set({ since: e.target.value })}
          />
        </Field>
        {owner.owner === "outside" && (
          <>
            <Field label="Owner's name" htmlFor="vehicle-owner-name">
              <input
                id="vehicle-owner-name"
                className={inputClass}
                maxLength={150}
                value={owner.name}
                onChange={(e) => set({ name: e.target.value })}
              />
            </Field>
            <Field label="Kind of owner" htmlFor="vehicle-owner-kind">
              <select
                id="vehicle-owner-kind"
                className={inputClass}
                value={owner.kind}
                onChange={(e) => set({ kind: e.target.value as OutsideOwnerKind | "" })}
              >
                <option value="">Not recorded</option>
                {(Object.keys(OUTSIDE_KIND_LABELS) as OutsideOwnerKind[]).map((k) => (
                  <option key={k} value={k}>
                    {OUTSIDE_KIND_LABELS[k]}
                  </option>
                ))}
              </select>
            </Field>
          </>
        )}
      </div>
    </fieldset>
  );
}

/** "Is it this one?": family vehicles like the one being typed, before adding a duplicate. */
function IsItThisOne({ values }: { values: VehicleValues }) {
  const [plateEnd, setPlateEnd] = useState("");
  const [params, setParams] = useState<MatchVehiclesParams | null>(null);
  const matches = useMatchVehicles(params ?? {}, { query: { enabled: params !== null } });
  const described = Boolean(values.nickname.trim() || values.make.trim() || values.model.trim());
  const check = () =>
    setParams({
      nickname: values.nickname.trim() || undefined,
      make: values.make.trim() || undefined,
      model: values.model.trim() || undefined,
      year: /^\d{4}$/.test(values.year.trim()) ? Number(values.year.trim()) : undefined,
      plate_last4: plateEnd.trim() || undefined,
    });
  return (
    <section className="mb-3 rounded border bg-slate-50 p-2" aria-label="Is it this one?">
      <h3 className="mb-1 text-sm font-medium">Already here?</h3>
      <div className="flex flex-wrap items-end gap-2">
        <Field
          label="Plate ends in"
          htmlFor="vehicle-plate-end"
          hint="Optional, up to 4 characters."
        >
          <input
            id="vehicle-plate-end"
            className={`${inputClass} max-w-24`}
            maxLength={4}
            value={plateEnd}
            onChange={(e) => setPlateEnd(e.target.value)}
          />
        </Field>
        <div className="mb-3">
          <Button onClick={check} disabled={!described || matches.isFetching}>
            Check
          </Button>
        </div>
      </div>
      {params !== null && matches.isError && <MutationError error={matches.error} what="check" />}
      {params !== null && matches.data && matches.data.length === 0 && (
        <p className="text-sm text-slate-600">No vehicle like it yet.</p>
      )}
      {matches.data && matches.data.length > 0 && (
        <ul className="space-y-1 text-sm">
          {matches.data.map(({ vehicle, plate_matches }) => (
            <li key={vehicle.id}>
              Is it this one?{" "}
              <Link to={vehiclePaths.vehicle(vehicle.id)} className="font-medium text-blue-700">
                {vehicle.label}
              </Link>
              {vehicleDescription(vehicle) && ` (${vehicleDescription(vehicle)})`}
              {vehicle.current_owner && `, owned by ${vehicle.current_owner}`}
              {plate_matches === true && (
                <span className="text-green-700"> · its plate ends that way</span>
              )}
              {plate_matches === false && (
                <span className="text-slate-600"> · no plate on record ends that way</span>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
