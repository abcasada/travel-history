import { useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { fieldErrors } from "../api/errors";
import {
  getGetMeQueryKey,
  getListPersonsQueryKey,
  type PersonOut,
  type PersonVisibility,
  useListPersons,
  useUpdatePerson,
} from "../api/generated";
import { useUnsavedInput } from "../auth/unsaved";
import { invalidateTrip } from "../trips/cache";
import { Button, inputClass } from "../ui/form";
import { MutationError, QueryState } from "../ui/QueryState";
import { personLabel } from "./label";

export const PERSON_VISIBILITY_LABELS: Record<PersonVisibility, string> = {
  family: "Family (everyone can add them to trips)",
  private: "Private (only you, and trips they're on)",
};

export function validatePerson(name: string): Record<string, string> {
  return name.trim() ? {} : { display_name: "A person needs a name." };
}

/** `/people`: the people you may change (yourself, people you added such as children; the
 * Admin may rename anyone). Others are listed read-only so names are easy to check. A nickname
 * ("Mamaw") shows before the full name everywhere in the app and finds the person in pickers
 * and spreadsheets; it never appears on public pages. */
export function PeoplePage() {
  const persons = useListPersons();
  return (
    <div className="p-4">
      <h2 className="mb-1 text-lg font-semibold">People</h2>
      <p className="mb-3 text-sm text-slate-600">
        Travellers on trips, with or without an account. Rename the people you manage, give them a
        nickname (what the family calls them, never shown on public pages) or choose who can see
        them.
      </p>
      <QueryState query={persons} what="people">
        {(rows) => {
          const editable = rows.filter((p) => p.can_edit);
          const others = rows.filter((p) => !p.can_edit);
          return (
            <>
              {editable.length === 0 ? (
                <p className="mb-3 text-sm text-slate-600">There's nobody you can change.</p>
              ) : (
                <ul className="mb-4 space-y-2">
                  {editable.map((p) => (
                    <PersonRow key={p.id} person={p} />
                  ))}
                </ul>
              )}
              {others.length > 0 && (
                <>
                  <h3 className="mb-1 font-medium">Everyone else</h3>
                  <ul className="flex flex-wrap gap-2 text-sm">
                    {others.map((p) => (
                      <li key={p.id} className="rounded-full bg-slate-100 px-2 py-0.5">
                        {personLabel(p)}
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </>
          );
        }}
      </QueryState>
    </div>
  );
}

function PersonRow({ person }: { person: PersonOut }) {
  const client = useQueryClient();
  const update = useUpdatePerson();
  const [draft, setDraft] = useState<{ name: string; nickname: string } | null>(null);
  const nickname = person.nickname ?? "";
  useUnsavedInput(
    draft !== null && (draft.name !== person.display_name || draft.nickname !== nickname),
  );
  const [shown, setShown] = useState<Record<string, string>>({});
  const errors = { ...fieldErrors(update.error), ...shown };
  // Names show on trips and in the participant pickers; "me" carries the person link.
  const refresh = () =>
    Promise.all([
      client.invalidateQueries({ queryKey: getListPersonsQueryKey() }),
      client.invalidateQueries({ queryKey: getGetMeQueryKey() }),
      invalidateTrip(client),
    ]);

  const rename = (event: FormEvent) => {
    event.preventDefault();
    if (draft === null) return;
    const problems = validatePerson(draft.name);
    setShown(problems);
    if (Object.keys(problems).length) return;
    // Only what changed, so a rename never touches a nickname someone else just set.
    const data: { display_name?: string; nickname?: string } = {};
    if (draft.name.trim() !== person.display_name) data.display_name = draft.name.trim();
    if (draft.nickname.trim() !== nickname) data.nickname = draft.nickname.trim();
    if (!Object.keys(data).length) {
      setDraft(null);
      return;
    }
    update.mutate(
      { personId: person.id, data },
      {
        onSuccess: async () => {
          await refresh();
          setDraft(null);
        },
      },
    );
  };

  return (
    <li className="flex flex-wrap items-center gap-2 text-sm">
      {draft === null ? (
        <span className="min-w-32 font-medium">
          {personLabel(person)}
          {person.is_me && <span className="text-slate-500"> (me)</span>}
          {!person.manages && <span className="text-slate-500"> (has an account)</span>}
        </span>
      ) : (
        <form
          onSubmit={rename}
          noValidate
          aria-label={`Rename ${person.display_name}`}
          className="flex flex-wrap items-start gap-1"
        >
          <div>
            <input
              aria-label="Name"
              className={`${inputClass} max-w-48`}
              maxLength={150}
              value={draft.name}
              onChange={(e) => setDraft({ ...draft, name: e.target.value })}
            />
            {errors.display_name && <p className="text-xs text-red-700">{errors.display_name}</p>}
          </div>
          <div>
            <input
              aria-label="Nickname"
              placeholder="Nickname (optional)"
              className={`${inputClass} max-w-40`}
              maxLength={80}
              value={draft.nickname}
              onChange={(e) => setDraft({ ...draft, nickname: e.target.value })}
            />
            {errors.nickname && <p className="text-xs text-red-700">{errors.nickname}</p>}
          </div>
          <Button type="submit" variant="primary" disabled={update.isPending}>
            Save
          </Button>
          <Button onClick={() => setDraft(null)}>Cancel</Button>
        </form>
      )}
      <select
        aria-label={`Who sees ${person.display_name}`}
        className={`${inputClass} max-w-72`}
        value={person.visibility}
        disabled={update.isPending}
        onChange={(e) =>
          update.mutate(
            { personId: person.id, data: { visibility: e.target.value as PersonVisibility } },
            { onSuccess: () => refresh() },
          )
        }
      >
        {(Object.keys(PERSON_VISIBILITY_LABELS) as PersonVisibility[]).map((v) => (
          <option key={v} value={v}>
            {PERSON_VISIBILITY_LABELS[v]}
          </option>
        ))}
      </select>
      {draft === null && (
        <Button
          variant="link"
          aria-label={`Rename ${person.display_name}`}
          onClick={() => setDraft({ name: person.display_name, nickname })}
        >
          Rename
        </Button>
      )}
      <MutationError
        error={Object.keys(fieldErrors(update.error)).length ? null : update.error}
        what="person"
      />
    </li>
  );
}
