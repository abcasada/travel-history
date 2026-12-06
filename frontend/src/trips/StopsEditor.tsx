import { type FormEvent, useEffect, useState } from "react";
import { fieldErrors } from "../api/errors";
import {
  type StopKind,
  type StopOut,
  type TripDetailOut,
  useCreateStop,
  useDeleteStop,
  useReverseGeocode,
  useUpdateStop,
} from "../api/generated";
import { changed, useUnsavedInput } from "../auth/unsaved";
import { browserZone, isValidZone, utcToZoned, zonedToUtc } from "../lib/time";
import type { LngLat } from "../map/store";
import { Button, Field, inputClass, Section } from "../ui/form";
import { MutationError } from "../ui/QueryState";
import { useInvalidateTrip } from "./cache";
import { PlaceInput, ZonedTimeInput } from "./inputs";
import { label, STOP_KIND_LABELS, STOP_KINDS } from "./labels";

type StopValues = {
  kind: StopKind;
  name: string;
  point: LngLat | null;
  arrive: string;
  depart: string;
  tz: string;
  notes: string;
};

function initial(stop?: StopOut): StopValues {
  const tz = stop?.tz || browserZone();
  return {
    kind: (stop?.kind as StopKind | undefined) ?? "destination",
    name: stop?.place.name ?? "",
    point: stop ? { lon: stop.place.lon, lat: stop.place.lat } : null,
    arrive: stop?.arrive_utc ? utcToZoned(stop.arrive_utc, tz) : "",
    depart: stop?.depart_utc ? utcToZoned(stop.depart_utc, tz) : "",
    tz,
    notes: stop?.notes ?? "",
  };
}

export function validateStop(v: StopValues): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!v.point) errors.place = "Set where the stop is.";
  if ((v.arrive || v.depart) && !isValidZone(v.tz)) errors.tz = "Unknown time zone.";
  if (v.arrive && v.depart && v.depart < v.arrive) errors.depart = "Leaving before arriving?";
  return errors;
}

const toUtc = (local: string, tz: string) => (local ? zonedToUtc(local, tz) : null);

/** The trip's stops (places along the way): list, add, edit, delete. Core editors only. */
export function StopsEditor({ trip }: { trip: TripDetailOut }) {
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const invalidate = useInvalidateTrip();
  const remove = useDeleteStop();
  return (
    <Section
      title="Stops"
      actions={
        editing === null && (
          <Button onClick={() => setEditing("new")} aria-label="Add stop">
            + Stop
          </Button>
        )
      }
    >
      <ul className="space-y-1">
        {trip.stops.map((stop) =>
          editing === stop.id ? (
            <li key={stop.id}>
              <StopForm trip={trip} stop={stop} onDone={() => setEditing(null)} />
            </li>
          ) : (
            <li key={stop.id} className="flex items-start justify-between gap-2 text-sm">
              <span>
                <span className="font-medium">{stop.place.name || "Unnamed place"}</span>{" "}
                <span className="text-slate-500">{label(STOP_KIND_LABELS, stop.kind)}</span>
                {stop.notes && (
                  <span className="block whitespace-pre-wrap text-xs text-slate-600">
                    {stop.notes}
                  </span>
                )}
              </span>
              {stop.can_edit && editing === null && (
                <span className="flex gap-2">
                  <Button variant="link" onClick={() => setEditing(stop.id)}>
                    Edit
                  </Button>
                  <Button
                    variant="link"
                    aria-label={`Delete stop ${stop.place.name}`}
                    onClick={() =>
                      remove.mutate({ stopId: stop.id }, { onSuccess: () => invalidate(trip.id) })
                    }
                  >
                    Delete
                  </Button>
                </span>
              )}
            </li>
          ),
        )}
      </ul>
      {trip.stops.length === 0 && editing === null && (
        <p className="text-sm text-slate-600">
          Add the places you went: where you stayed, visited or passed through.
        </p>
      )}
      <MutationError error={remove.error} what="stop" />
      {editing === "new" && <StopForm trip={trip} onDone={() => setEditing(null)} />}
    </Section>
  );
}

function StopForm({
  trip,
  stop,
  onDone,
}: {
  trip: TripDetailOut;
  stop?: StopOut;
  onDone: () => void;
}) {
  const [loaded] = useState(() => initial(stop));
  const [values, setValues] = useState(loaded);
  useUnsavedInput(changed(values, loaded));
  const [shown, setShown] = useState<Record<string, string>>({});
  const [suggested, setSuggested] = useState("");
  // A point picked on the map or typed as coordinates comes without a name: the server names
  // it offline ("near Salina, Kansas, United States", D-170); nothing leaves the server.
  const [unnamedPoint, setUnnamedPoint] = useState<LngLat | null>(null);
  const near = useReverseGeocode(
    { lon: unnamedPoint?.lon ?? 0, lat: unnamedPoint?.lat ?? 0 },
    { query: { enabled: unnamedPoint !== null, staleTime: Number.POSITIVE_INFINITY } },
  );
  const nearLabel = unnamedPoint ? (near.data?.label ?? "") : "";
  useEffect(() => {
    if (!nearLabel) return;
    // Fills an empty or earlier suggested name, never a typed one (that gets a button).
    setValues((v) => (!v.name.trim() || v.name === suggested ? { ...v, name: nearLabel } : v));
    setSuggested(nearLabel);
  }, [nearLabel, suggested]);
  const invalidate = useInvalidateTrip();
  const create = useCreateStop();
  const update = useUpdateStop();
  const mutation = stop ? update : create;
  const errors = { ...fieldErrors(mutation.error), ...shown };
  const set = (change: Partial<StopValues>) => setValues((v) => ({ ...v, ...change }));

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const problems = validateStop(values);
    setShown(problems);
    if (Object.keys(problems).length || !values.point) return;
    const times = {
      arrive_utc: toUtc(values.arrive, values.tz),
      depart_utc: toUtc(values.depart, values.tz),
      tz: values.tz,
      notes: values.notes,
    };
    const place = { name: values.name.trim(), lon: values.point.lon, lat: values.point.lat };
    const done = {
      onSuccess: async () => {
        await invalidate(trip.id);
        onDone();
      },
    };
    if (stop) {
      // A place belongs to whoever created it; a changed name or point is a new place.
      const moved =
        place.name !== stop.place.name ||
        place.lon !== stop.place.lon ||
        place.lat !== stop.place.lat;
      update.mutate(
        { stopId: stop.id, data: { kind: values.kind, ...times, ...(moved ? { place } : {}) } },
        done,
      );
    } else {
      create.mutate({ tripId: trip.id, data: { kind: values.kind, ...times, place } }, done);
    }
  };

  const pickLabel = stop ? `the stop "${stop.place.name || "unnamed"}"` : "the new stop";
  return (
    <form
      onSubmit={submit}
      noValidate
      aria-label={stop ? "Edit stop" : "New stop"}
      className="my-2 rounded border bg-slate-50 p-3"
    >
      <div className="grid grid-cols-2 gap-3">
        <Field label="Place name" htmlFor="stop-name" error={errors.name}>
          <input
            id="stop-name"
            className={inputClass}
            value={values.name}
            maxLength={200}
            onChange={(e) => set({ name: e.target.value })}
          />
          {nearLabel && values.name === nearLabel && (
            <p className="mt-0.5 text-xs text-slate-500">Suggested from the location.</p>
          )}
          {nearLabel && values.name.trim() && values.name !== nearLabel && (
            <Button variant="link" onClick={() => set({ name: nearLabel })}>
              Use “{nearLabel}”
            </Button>
          )}
        </Field>
        <Field label="Kind" htmlFor="stop-kind" error={errors.kind}>
          <select
            id="stop-kind"
            className={inputClass}
            value={values.kind}
            onChange={(e) => set({ kind: e.target.value as StopKind })}
          >
            {STOP_KINDS.map((k) => (
              <option key={k} value={k}>
                {STOP_KIND_LABELS[k]}
              </option>
            ))}
          </select>
        </Field>
      </div>
      <div className="mb-3">
        <span className="mb-0.5 block text-sm font-medium text-slate-700">Location</span>
        <PlaceInput
          value={values.point}
          pickLabel={pickLabel}
          error={errors.place ?? errors.lon ?? errors.lat}
          onChange={(point, name, zone) => {
            // A suggested name replaces an empty or earlier suggested one, never a typed one;
            // a city's zone applies while no times are entered (they're read in that zone).
            const rename = name && (!values.name || values.name === suggested);
            const rezone = zone && !values.arrive && !values.depart;
            set({ point, ...(rename ? { name } : {}), ...(rezone ? { tz: zone } : {}) });
            if (rename) setSuggested(name);
            setUnnamedPoint(name ? null : point);
          }}
        />
      </div>
      <div className="mb-3 grid gap-2">
        <ZonedTimeInput
          label="Arrived"
          local={values.arrive}
          zone={values.tz}
          error={errors.arrive_utc ?? errors.tz}
          onChange={(arrive, tz) => set({ arrive, tz })}
        />
        <ZonedTimeInput
          label="Left"
          local={values.depart}
          zone={values.tz}
          error={errors.depart ?? errors.depart_utc}
          onChange={(depart, tz) => set({ depart, tz })}
        />
      </div>
      <Field label="Stop notes" htmlFor="stop-notes" error={errors.notes}>
        <textarea
          id="stop-notes"
          className={inputClass}
          rows={2}
          maxLength={20000}
          value={values.notes}
          onChange={(e) => set({ notes: e.target.value })}
        />
      </Field>
      <MutationError
        error={Object.keys(fieldErrors(mutation.error)).length ? null : mutation.error}
        what="stop"
      />
      <div className="flex gap-2">
        <Button type="submit" variant="primary" disabled={mutation.isPending}>
          {stop ? "Save stop" : "Add stop"}
        </Button>
        <Button onClick={onDone}>Cancel</Button>
      </div>
    </form>
  );
}
