import { type FormEvent, useEffect, useId, useMemo, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { fieldErrors } from "../api/errors";
import {
  type HomePeriodIn,
  type HomePeriodOut,
  type HomePeriodPatch,
  useCreateHomePeriod,
  useListHomePeriods,
  useListPersons,
  useUpdateHomePeriod,
} from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { changed, useUnsavedInput } from "../auth/unsaved";
import type { LngLat } from "../map/store";
import { personLabel } from "../people/label";
import { CitySearch, cityLabel, formatPoint } from "../trips/inputs";
import { Button, Field, inputClass } from "../ui/form";
import { MutationError, QueryState } from "../ui/QueryState";
import { useInvalidateHomes } from "./cache";
import type { GapPrefill } from "./HomesPage";
import { OverlapOffer } from "./HomesPage";
import { homePaths } from "./paths";
import {
  conflictsOf,
  fromDateInput,
  KIND_LABELS,
  type Kind,
  PRECISION_LABELS,
  type Precision,
  toDateInput,
} from "./periods";
import { useHomePin } from "./store";

export type Values = {
  personId: string;
  kind: Kind;
  label: string;
  address: string;
  fromPrecision: Precision;
  from: string;
  noStart: boolean;
  toPrecision: Precision;
  to: string;
  current: boolean;
  overlap: boolean;
};

/** Every status the editor may open (a rejected suggestion is edited only after confirming). */
const ALL_STATUSES: ("suggested" | "confirmed" | "rejected")[] = [
  "suggested",
  "confirmed",
  "rejected",
];

export function initial(
  existing?: HomePeriodOut,
  prefill?: { person?: number | null; gap?: GapPrefill },
): Values {
  if (existing) {
    const fromPrecision = existing.from_precision as Precision;
    const toPrecision = existing.to_precision as Precision;
    return {
      personId: String(existing.person_id),
      kind: existing.kind as Kind,
      label: existing.label,
      address: existing.address,
      fromPrecision,
      from: toDateInput(existing.valid_from, fromPrecision),
      noStart: existing.valid_from === null,
      toPrecision,
      to: toDateInput(existing.valid_to, toPrecision),
      current: existing.valid_to === null,
      overlap: existing.overlap_allowed,
    };
  }
  const gap = prefill?.gap;
  // Childhood homes are usually known to the year; a gap's dates come to the day.
  return {
    personId: prefill?.person ? String(prefill.person) : "",
    kind: "home",
    label: "",
    address: "",
    fromPrecision: gap ? "day" : "year",
    from: gap?.from ?? "",
    noStart: false,
    toPrecision: gap ? "day" : "year",
    to: gap?.to ?? "",
    current: false,
    overlap: false,
  };
}

const DATE_HINTS: Record<Precision, string> = {
  year: "a year, like 1990",
  month: "a month",
  day: "a date",
  approximate: "a rough date",
  exact: "a date",
};

/** What the user can fix before sending; keys are API field names (or "place"). */
export function validate(values: Values, pin: LngLat | null): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!pin && !values.address.trim()) {
    errors.place = "Put a pin on the map or type an address.";
  }
  const from = values.noStart ? null : fromDateInput(values.from, values.fromPrecision, "from");
  const to = values.current ? null : fromDateInput(values.to, values.toPrecision, "to");
  if (!values.noStart && from === null) {
    errors.valid_from = `Enter ${DATE_HINTS[values.fromPrecision]}, or tick "Start unknown".`;
  }
  if (!values.current && to === null) {
    errors.valid_to = `Enter ${DATE_HINTS[values.toPrecision]}, or tick "Still there".`;
  }
  if (from && to && to < from) errors.valid_to = "The end is before the start.";
  return errors;
}

/** The create payload; a stored month or year covers all of it (periods.ts). */
export function toPayload(values: Values, pin: LngLat | null): HomePeriodIn {
  return {
    ...(values.personId ? { person_id: Number(values.personId) } : {}),
    lon: pin?.lon ?? null,
    lat: pin?.lat ?? null,
    address: values.address.trim(),
    label: values.label.trim(),
    valid_from: values.noStart ? null : fromDateInput(values.from, values.fromPrecision, "from"),
    valid_to: values.current ? null : fromDateInput(values.to, values.toPrecision, "to"),
    from_precision: values.fromPrecision,
    to_precision: values.toPrecision,
    kind: values.kind,
    overlap_allowed: values.overlap,
  };
}

/** Only what changed (the API's PATCH changes only the fields sent); a moved pin sends both
 * coordinates. The person can't change. */
export function toPatch(
  values: Values,
  pin: LngLat | null,
  base: Values,
  basePin: LngLat | null,
): HomePeriodPatch {
  const next = toPayload(values, pin);
  const before = toPayload(base, basePin);
  const patch: Record<string, unknown> = {};
  for (const key of Object.keys(next) as (keyof HomePeriodIn)[]) {
    if (key === "person_id" || key === "lon" || key === "lat") continue;
    if (next[key] !== before[key]) patch[key] = next[key];
  }
  if (next.lon !== before.lon || next.lat !== before.lat) {
    patch.lon = next.lon;
    patch.lat = next.lat;
  }
  return patch as HomePeriodPatch;
}

function samePoint(a: LngLat | null, b: LngLat | null): boolean {
  return a === b || (a !== null && b !== null && a.lon === b.lon && a.lat === b.lat);
}

/** `/homes/new`: enter a home by hand. Router state may carry the person and a gap's dates. */
export function HomeNewPage() {
  const location = useLocation();
  const state = (location.state ?? {}) as { person?: number; gap?: GapPrefill };
  return <HomeForm prefill={state} />;
}

/** `/homes/:periodId/edit`. There is no by-id endpoint, so the period comes from the list of
 * everything the user manages (family scale). */
export function HomeEditPage() {
  const id = Number(useParams().periodId);
  const valid = Number.isInteger(id) && id > 0;
  const list = useListHomePeriods({ status: ALL_STATUSES }, { query: { enabled: valid } });
  if (!valid) return <NotFound />;
  return (
    <QueryState query={list} what="home">
      {(rows) => {
        const period = rows.find((r) => r.id === id);
        if (!period) return <NotFound />;
        if (!period.editable) {
          return (
            <div className="p-4 text-sm">
              <p>You can't edit this home.</p>
              <Link to={homePaths.list} className="text-blue-700 hover:underline">
                Back to homes
              </Link>
            </div>
          );
        }
        return <HomeForm key={period.id} existing={period} siblings={rows} />;
      }}
    </QueryState>
  );
}

function NotFound() {
  return (
    <p className="p-4 text-sm text-red-700" role="alert">
      This home doesn't exist or isn't shared with you.
    </p>
  );
}

function HomeForm({
  existing,
  siblings = [],
  prefill,
}: {
  existing?: HomePeriodOut;
  siblings?: HomePeriodOut[];
  prefill?: { person?: number; gap?: GapPrefill };
}) {
  const me = useMe();
  const navigate = useNavigate();
  const invalidate = useInvalidateHomes();
  const persons = useListPersons({ query: { enabled: !existing } });
  const mine = (persons.data ?? []).filter((p) => p.is_me || p.manages);
  const create = useCreateHomePeriod();
  const update = useUpdateHomePeriod();
  const mutation = existing ? update : create;

  const basePin = useMemo<LngLat | null>(
    () =>
      existing?.lon != null && existing.lat != null
        ? { lon: existing.lon, lat: existing.lat }
        : null,
    [existing],
  );
  const base = useMemo(
    () => initial(existing, { person: prefill?.person ?? me.person_id, gap: prefill?.gap }),
    [existing, prefill?.person, prefill?.gap, me.person_id],
  );
  const [values, setValues] = useState<Values>(base);
  const [shown, setShown] = useState<Record<string, string>>({});
  const [cityName, setCityName] = useState("");
  const pin = useHomePin((s) => s.pin);
  const setPin = useHomePin((s) => s.setPin);

  // The map shows the editor's pin while it is open; it is forgotten when the editor closes.
  useEffect(() => {
    setPin(basePin, basePin !== null);
    return () => setPin(null);
  }, [basePin, setPin]);

  useUnsavedInput(changed({ values, pin }, { values: base, pin: basePin }));

  const set = <K extends keyof Values>(key: K, value: Values[K]) =>
    setValues((v) => ({ ...v, [key]: value }));

  const setPrecision = (bound: "from" | "to", precision: Precision) =>
    setValues((v) => {
      const [pKey, tKey] =
        bound === "from" ? (["fromPrecision", "from"] as const) : (["toPrecision", "to"] as const);
      const date = fromDateInput(v[tKey], v[pKey], bound);
      return { ...v, [pKey]: precision, [tKey]: date ? toDateInput(date, precision) : v[tKey] };
    });

  const personId = Number(values.personId) || existing?.person_id || me.person_id;
  const done = async () => {
    await invalidate();
    navigate(homePaths.forPerson(personId ?? null));
  };

  const save = (overlap = false) => {
    const vals = overlap ? { ...values, overlap: true } : values;
    if (overlap) setValues(vals);
    if (existing) {
      const patch = toPatch(vals, pin, base, basePin);
      // Saving a suggestion confirms it, even unchanged (rule 7: the user's word from now on).
      if (existing.status !== "confirmed") patch.status = "confirmed";
      if (Object.keys(patch).length === 0) return Promise.resolve(null);
      return update.mutateAsync({ periodId: existing.id, data: patch });
    }
    return create.mutateAsync({ data: toPayload(vals, pin) });
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const problems = validate(values, pin);
    setShown(problems);
    if (Object.keys(problems).length) return;
    void save().then(done, () => {});
  };

  const errors = { ...fieldErrors(mutation.error), ...shown };
  const conflicts = conflictsOf(mutation.error);
  const ids = { kind: useId(), label: useId(), address: useId(), person: useId() };
  const title = existing
    ? existing.status === "suggested"
      ? "Check the suggested home"
      : "Edit home"
    : "Add a home";

  const pinText = pin
    ? samePoint(pin, basePin) && existing?.near
      ? existing.near
      : cityName && pin
        ? `near ${cityName} (drag the pin to the exact spot)`
        : formatPoint(pin)
    : "No pin yet";

  return (
    <div className="p-4">
      <h2 className="mb-3 text-lg font-semibold">{title}</h2>
      <form noValidate aria-label={title} onSubmit={submit} className="max-w-xl">
        {!existing && mine.length > 1 && (
          <Field label="Whose home" htmlFor={ids.person}>
            <select
              id={ids.person}
              className={inputClass}
              value={values.personId}
              onChange={(e) => set("personId", e.target.value)}
            >
              {mine.map((p) => (
                <option key={p.id} value={p.id}>
                  {personLabel(p)}
                  {p.is_me ? " (me)" : ""}
                </option>
              ))}
            </select>
          </Field>
        )}
        <Field
          label="Kind"
          htmlFor={ids.kind}
          hint="A long stay is time away from home, like a work assignment."
        >
          <select
            id={ids.kind}
            className={inputClass}
            value={values.kind}
            onChange={(e) => set("kind", e.target.value as Kind)}
          >
            {(Object.keys(KIND_LABELS) as Kind[]).map((k) => (
              <option key={k} value={k}>
                {KIND_LABELS[k]}
              </option>
            ))}
          </select>
        </Field>
        <Field
          label="Name"
          htmlFor={ids.label}
          hint="Optional, e.g. Grandma's farm."
          error={errors.label}
        >
          <input
            id={ids.label}
            className={inputClass}
            maxLength={100}
            value={values.label}
            onChange={(e) => set("label", e.target.value)}
          />
        </Field>
        <fieldset className="mb-3 rounded border p-2" aria-label="Place">
          <legend className="px-1 text-sm font-medium text-slate-700">Place</legend>
          <p className="mb-1 text-sm" data-testid="home-pin">
            {pinText}
          </p>
          <p className="mb-2 text-xs text-slate-500">
            Find the town, then click the map or drag the pin to the exact spot.
          </p>
          <CitySearch
            label="Find a town or city"
            onSelect={(p) => {
              setPin({ lon: p.lon, lat: p.lat }, true);
              setCityName(cityLabel(p));
            }}
          />
          {pin && (
            <div className="mt-1">
              <Button
                variant="link"
                onClick={() => {
                  setPin(null);
                  setCityName("");
                }}
              >
                Remove the pin
              </Button>
            </div>
          )}
          <div className="mt-2">
            <Field
              label="Address"
              htmlFor={ids.address}
              hint="Optional; kept as typed, never looked up online."
              error={errors.address}
            >
              <input
                id={ids.address}
                className={inputClass}
                maxLength={300}
                value={values.address}
                onChange={(e) => set("address", e.target.value)}
              />
            </Field>
          </div>
          {(errors.place || errors.lon || errors.lat) && (
            <p className="text-xs text-red-700">{errors.place ?? errors.lon ?? errors.lat}</p>
          )}
        </fieldset>
        <DateBound
          bound="from"
          legend="From"
          precision={values.fromPrecision}
          text={values.from}
          open={values.noStart}
          openLabel="Start unknown"
          error={errors.valid_from}
          onPrecision={(p) => setPrecision("from", p)}
          onText={(t) => set("from", t)}
          onOpen={(o) => set("noStart", o)}
        />
        <DateBound
          bound="to"
          legend="To"
          precision={values.toPrecision}
          text={values.to}
          open={values.current}
          openLabel="Still there"
          error={errors.valid_to}
          onPrecision={(p) => setPrecision("to", p)}
          onText={(t) => set("to", t)}
          onOpen={(o) => set("current", o)}
        />
        <label className="mb-3 flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={values.overlap}
            onChange={(e) => set("overlap", e.target.checked)}
          />
          May overlap other homes (two homes at once)
        </label>
        <div className="flex gap-2">
          <Button type="submit" variant="primary" disabled={mutation.isPending}>
            {existing && existing.status !== "confirmed" ? "Confirm" : "Save"}
          </Button>
          <Link
            to={homePaths.forPerson(personId ?? null)}
            className="rounded-md border px-3 py-1.5 text-sm hover:bg-slate-100"
          >
            Cancel
          </Link>
        </div>
        {conflicts.length > 0 ? (
          <OverlapOffer
            conflicts={conflicts}
            periods={siblings}
            retry={() => save(true)}
            onDone={done}
          />
        ) : (
          !Object.keys(fieldErrors(mutation.error)).length && (
            <MutationError error={mutation.error} what="home" />
          )
        )}
      </form>
    </div>
  );
}

/** One end of a period: how precisely it is known, the date in that precision, or open. */
function DateBound({
  bound,
  legend,
  precision,
  text,
  open,
  openLabel,
  error,
  onPrecision,
  onText,
  onOpen,
}: {
  bound: "from" | "to";
  legend: string;
  precision: Precision;
  text: string;
  open: boolean;
  openLabel: string;
  error?: string;
  onPrecision: (p: Precision) => void;
  onText: (t: string) => void;
  onOpen: (o: boolean) => void;
}) {
  const id = useId();
  const choices = (Object.keys(PRECISION_LABELS) as Precision[]).filter(
    (p) => p !== "exact" || precision === "exact",
  );
  const type = precision === "year" ? "number" : precision === "month" ? "month" : "date";
  return (
    <fieldset className="mb-3 rounded border p-2" aria-label={legend}>
      <legend className="px-1 text-sm font-medium text-slate-700">{legend}</legend>
      <label className="mb-2 flex items-center gap-2 text-sm">
        <input type="checkbox" checked={open} onChange={(e) => onOpen(e.target.checked)} />
        {openLabel}
      </label>
      {!open && (
        <div className="flex flex-wrap gap-2">
          <div>
            <label className="block text-xs text-slate-600" htmlFor={`${id}-p`}>
              {legend} precision
            </label>
            <select
              id={`${id}-p`}
              className={inputClass}
              value={precision}
              onChange={(e) => onPrecision(e.target.value as Precision)}
            >
              {choices.map((p) => (
                <option key={p} value={p}>
                  {PRECISION_LABELS[p]}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-xs text-slate-600" htmlFor={`${id}-d`}>
              {legend} {precision === "year" ? "year" : precision === "month" ? "month" : "date"}
            </label>
            <input
              id={`${id}-d`}
              type={type}
              inputMode={type === "number" ? "numeric" : undefined}
              min={type === "number" ? 1800 : undefined}
              max={type === "number" ? 2200 : undefined}
              placeholder={type === "month" ? "YYYY-MM" : type === "number" ? "1990" : undefined}
              className={inputClass}
              value={text}
              onChange={(e) => onText(e.target.value)}
              aria-invalid={error ? true : undefined}
            />
          </div>
        </div>
      )}
      {error && <p className="mt-1 text-xs text-red-700">{error}</p>}
      {bound === "to" && open && (
        <p className="text-xs text-slate-500">An open end means this is the current home.</p>
      )}
    </fieldset>
  );
}
