/**
 * The leg form's vehicle picker (item 23, D-240): any vehicle the user can see, or a rental
 * added on the spot. A leg whose vehicle the user can't see shows "None" here, and the leg form
 * sends `vehicle_id` only when the choice changes, so editing such a leg never clears it.
 */
import { type FormEvent, useState } from "react";
import { fieldErrors } from "../api/errors";
import { useCreateRental, useListVehicles, type VehicleDetailOut } from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { useUnsavedInput } from "../auth/unsaved";
import { Button, Field, inputClass } from "../ui/form";
import { MutationError } from "../ui/QueryState";
import { useInvalidateVehicles } from "./cache";

export function VehiclePicker({
  value,
  onChange,
  error,
}: {
  value: string;
  onChange: (vehicleId: string) => void;
  error?: string;
}) {
  const me = useMe();
  const vehicles = useListVehicles();
  const [adding, setAdding] = useState(false);
  return (
    <div className="mb-3">
      <Field label="Vehicle" htmlFor="leg-vehicle" error={error}>
        <select
          id="leg-vehicle"
          className={inputClass}
          value={value}
          onChange={(e) => onChange(e.target.value)}
        >
          <option value="">None</option>
          {(vehicles.data ?? []).map((v) => (
            <option key={v.id} value={String(v.id)}>
              {v.label}
              {v.is_rental ? " (rental)" : ""}
            </option>
          ))}
        </select>
      </Field>
      {me.role !== "viewer" &&
        (adding ? (
          <RentalForm
            onCancel={() => setAdding(false)}
            onCreated={(v) => {
              setAdding(false);
              onChange(String(v.id));
            }}
          />
        ) : (
          <Button variant="link" onClick={() => setAdding(true)}>
            + Add a rental
          </Button>
        ))}
    </div>
  );
}

/** A rental in one step: the company owns it, for the days it was rented. Not a <form>: it
 * sits inside the leg form, and forms can't nest. */
export function RentalForm({
  onCreated,
  onCancel,
}: {
  onCreated: (vehicle: VehicleDetailOut) => void;
  onCancel: () => void;
}) {
  const [values, setValues] = useState({ company: "", make: "", model: "", from: "", to: "" });
  const [shown, setShown] = useState<Record<string, string>>({});
  useUnsavedInput(Object.values(values).some(Boolean));
  const create = useCreateRental();
  const invalidate = useInvalidateVehicles();
  const errors = { ...fieldErrors(create.error), ...shown };
  const set = (change: Partial<typeof values>) => setValues((v) => ({ ...v, ...change }));

  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    const problems: Record<string, string> = {};
    if (!values.company.trim()) problems.company = "Name the rental company.";
    if (values.from && values.to && values.to <= values.from)
      problems.valid_to = "Returned before it was picked up.";
    setShown(problems);
    if (Object.keys(problems).length) return;
    create.mutate(
      {
        data: {
          company: values.company.trim(),
          make: values.make.trim(),
          model: values.model.trim(),
          valid_from: values.from || null,
          valid_to: values.to || null,
        },
      },
      {
        onSuccess: async (vehicle) => {
          await invalidate([vehicle.id]);
          onCreated(vehicle);
        },
      },
    );
  };

  return (
    <fieldset className="mt-1 rounded border bg-white p-2" aria-label="New rental">
      <legend className="px-1 text-sm font-medium">New rental</legend>
      <div className="grid grid-cols-3 gap-2">
        <Field label="Rental company" htmlFor="rental-company" error={errors.company}>
          <input
            id="rental-company"
            className={inputClass}
            maxLength={150}
            value={values.company}
            onChange={(e) => set({ company: e.target.value })}
          />
        </Field>
        <Field label="Make" htmlFor="rental-make" error={errors.make}>
          <input
            id="rental-make"
            className={inputClass}
            maxLength={64}
            value={values.make}
            onChange={(e) => set({ make: e.target.value })}
          />
        </Field>
        <Field label="Model" htmlFor="rental-model" error={errors.model}>
          <input
            id="rental-model"
            className={inputClass}
            maxLength={64}
            value={values.model}
            onChange={(e) => set({ model: e.target.value })}
          />
        </Field>
        <Field label="Picked up" htmlFor="rental-from" error={errors.valid_from}>
          <input
            id="rental-from"
            type="date"
            className={inputClass}
            value={values.from}
            onChange={(e) => set({ from: e.target.value })}
          />
        </Field>
        <Field label="Returned" htmlFor="rental-to" error={errors.valid_to}>
          <input
            id="rental-to"
            type="date"
            className={inputClass}
            value={values.to}
            onChange={(e) => set({ to: e.target.value })}
          />
        </Field>
      </div>
      <MutationError
        error={Object.keys(fieldErrors(create.error)).length ? null : create.error}
        what="rental"
      />
      <div className="flex gap-2">
        <Button variant="primary" disabled={create.isPending} onClick={() => submit()}>
          Add rental
        </Button>
        <Button onClick={onCancel}>Cancel</Button>
      </div>
    </fieldset>
  );
}
