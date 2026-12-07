import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import {
  type DetectionSettingsOut,
  getGetDetectionSettingsQueryKey,
  useGetDetectionSettings,
  useSetDetectionSettings,
} from "../api/generated";
import { useDistanceUnit } from "../stats/units";
import { Button, Field, inputClass } from "../ui/form";
import { MutationError, QueryState } from "../ui/QueryState";
import {
  display,
  NUMBER_FIELDS,
  type SettingsErrors,
  type SettingsForm,
  toForm,
  toValues,
  validate,
} from "./settings";

/**
 * "Detection settings" on the review page (D-250): the thresholds trip detection uses
 * (trip-detection.md §11), with their defaults. Saving runs detection again over all history:
 * unreviewed suggestions are rebuilt; trips you accepted never change (rule 7).
 */
export function DetectionSettings({ onQueued }: { onQueued: () => void }) {
  const query = useGetDetectionSettings();
  return (
    <details className="mb-4 rounded border p-2 text-sm" data-testid="detection-settings">
      <summary className="cursor-pointer font-medium">Detection settings</summary>
      <QueryState query={query} what="detection settings">
        {(data) => <SettingsEditor settings={data} onQueued={onQueued} />}
      </QueryState>
    </details>
  );
}

function SettingsEditor({
  settings,
  onQueued,
}: {
  settings: DetectionSettingsOut;
  onQueued: () => void;
}) {
  const client = useQueryClient();
  const [unit] = useDistanceUnit();
  const [form, setForm] = useState<SettingsForm>(() => toForm(settings.values, unit));
  const [errors, setErrors] = useState<SettingsErrors>({});
  const [saved, setSaved] = useState(false);
  const save = useSetDetectionSettings();

  const set = (key: keyof SettingsForm, value: string) => {
    setSaved(false);
    setForm((f) => ({ ...f, [key]: value }));
  };
  const submit = () => {
    const found = validate(form, settings.bounds, unit);
    setErrors(found);
    if (Object.keys(found).length) return;
    save.mutate(
      {
        data: {
          values: Object.fromEntries(
            Object.entries(toValues(form, unit, [settings.values, settings.defaults])),
          ),
          detect: true,
        },
      },
      {
        onSuccess: (data) => {
          setSaved(true);
          if (data.queued) onQueued();
          client.setQueryData(getGetDetectionSettingsQueryKey(), data);
        },
      },
    );
  };

  return (
    <form
      className="mt-2 max-w-xl"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <p className="mb-3 text-slate-600">
        How trips are found in your location history. Saving looks for trips again in all your
        history: suggestions you haven't reviewed are rebuilt; trips you accepted never change.
      </p>
      {NUMBER_FIELDS.map((field) => {
        const id = `detect-${field.key}`;
        const unitLabel = field.scale(unit).unit;
        return (
          <Field
            key={field.key}
            label={`${field.label} (${unitLabel})`}
            htmlFor={id}
            error={errors[field.key]}
            hint={`${field.hint} Default: ${display(field, settings.defaults[field.key], unit)} ${unitLabel}.`}
          >
            <input
              id={id}
              className={inputClass}
              inputMode="decimal"
              value={form[field.key]}
              aria-invalid={errors[field.key] ? true : undefined}
              aria-describedby={errors[field.key] ? `${id}-error` : undefined}
              onChange={(e) => set(field.key, e.target.value)}
            />
          </Field>
        );
      })}
      <fieldset className="mb-3">
        <legend className="mb-0.5 text-sm font-medium text-slate-700">Night window</legend>
        <p className="mb-1 text-xs text-slate-500">
          Where you are between these local times decides where you spent the night. Default:{" "}
          {settings.defaults.night_start}–{settings.defaults.night_end}.
        </p>
        <div className="flex gap-3">
          {(["night_start", "night_end"] as const).map((key) => (
            <Field
              key={key}
              label={key === "night_start" ? "From" : "To"}
              htmlFor={`detect-${key}`}
              error={errors[key]}
            >
              <input
                id={`detect-${key}`}
                type="time"
                className={inputClass}
                value={form[key]}
                aria-invalid={errors[key] ? true : undefined}
                onChange={(e) => set(key, e.target.value)}
              />
            </Field>
          ))}
        </div>
      </fieldset>
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" variant="primary" disabled={save.isPending}>
          Save and detect again
        </Button>
        <Button
          disabled={save.isPending}
          onClick={() => {
            setErrors({});
            setSaved(false);
            setForm(toForm(settings.defaults, unit));
          }}
        >
          Use the defaults
        </Button>
      </div>
      {saved && (
        <p role="status" className="mt-2">
          Saved. Looking for trips again with these settings; new suggestions appear below.
        </p>
      )}
      <MutationError error={save.error} what="the settings" />
    </form>
  );
}
