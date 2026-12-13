import { useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { Link } from "react-router";
import { errorMessage, fieldErrors } from "../api/errors";
import {
  type AccessRequestOut,
  type AdminAccountOut,
  getListAdminAccountsQueryKey,
  getListAllowlistQueryKey,
  useAddAllowlistEntry,
  useLinkAccountPerson,
  useListAccessRequests,
  useListAdminAccounts,
  useListAllowlist,
  useListPersons,
  useRemoveAllowlistEntry,
} from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { useUnsavedInput } from "../auth/unsaved";
import { Button, inputClass, Section } from "../ui/form";
import { MutationError, QueryState } from "../ui/QueryState";
import { ReauthNotice } from "./ReauthNotice";
import { isReauthError, useFreshSignIn } from "./reauth";

export const adminPaths = {
  home: "/admin",
  request: (id: number) => `/admin/requests/${id}`,
};

export const STATUS_LABELS: Record<string, string> = {
  pending: "Waiting",
  approved: "Approved",
  rejected: "Rejected",
};

function when(value: string) {
  return new Date(value).toLocaleString();
}

/** `/admin` (the Admin only): requests to join, the allowlist, and new accounts to link to the
 * person already on their trips (auth.md §7.3). */
export function AdminPage() {
  const me = useMe();
  if (me.role !== "admin") {
    return <p className="p-4 text-sm text-slate-600">Only the Admin sees this page.</p>;
  }
  return (
    <div className="space-y-2 p-4">
      <h2 className="text-lg font-semibold">Access requests</h2>
      <Requests />
      <Allowlist />
      <Accounts />
    </div>
  );
}

function Requests() {
  const requests = useListAccessRequests();
  return (
    <Section title="Requests to join">
      <QueryState query={requests} what="the requests">
        {(rows) =>
          rows.length === 0 ? (
            <p className="text-sm text-slate-600">No requests yet.</p>
          ) : (
            <ul className="divide-y rounded border">
              {sortRequests(rows).map((row) => (
                <li key={row.id} className="p-2 text-sm">
                  <Link to={adminPaths.request(row.id)} className="font-medium text-blue-800">
                    {row.name}
                  </Link>{" "}
                  <span className="text-slate-600">
                    ({row.relationship}) · {row.email} · {when(row.created_at)}
                  </span>{" "}
                  <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs">
                    {STATUS_LABELS[row.status] ?? row.status}
                  </span>
                </li>
              ))}
            </ul>
          )
        }
      </QueryState>
    </Section>
  );
}

/** Waiting requests first, each group newest first (the server sends newest first). */
export function sortRequests(rows: AccessRequestOut[]): AccessRequestOut[] {
  return [...rows].sort((a, b) => Number(b.status === "pending") - Number(a.status === "pending"));
}

function Allowlist() {
  const entries = useListAllowlist();
  const queryClient = useQueryClient();
  const refresh = () => queryClient.invalidateQueries({ queryKey: getListAllowlistQueryKey() });
  const remove = useRemoveAllowlistEntry({ mutation: { onSuccess: refresh } });
  return (
    <Section title="Allowlist">
      <p className="mb-2 text-sm text-slate-600">
        A request from one of these addresses is approved without asking you; you get an email
        saying so.
      </p>
      <QueryState query={entries} what="the allowlist">
        {(rows) => (
          <ul className="mb-2 divide-y rounded border">
            {rows.length === 0 && <li className="p-2 text-sm text-slate-600">Empty.</li>}
            {rows.map((entry) => (
              <li key={entry.id} className="flex items-center justify-between gap-2 p-2 text-sm">
                <span>
                  {entry.email}
                  {entry.note && <span className="text-slate-600"> · {entry.note}</span>}
                </span>
                <Button
                  variant="link"
                  aria-label={`Remove ${entry.email}`}
                  disabled={remove.isPending}
                  onClick={() => remove.mutate({ entryId: entry.id })}
                >
                  Remove
                </Button>
              </li>
            ))}
          </ul>
        )}
      </QueryState>
      <AllowlistForm onAdded={refresh} />
    </Section>
  );
}

function AllowlistForm({ onAdded }: { onAdded: () => void }) {
  const [email, setEmail] = useState("");
  const [note, setNote] = useState("");
  const signIn = useFreshSignIn();
  useUnsavedInput(email.trim() !== "");
  const add = useAddAllowlistEntry({
    mutation: {
      onSuccess: () => {
        setEmail("");
        setNote("");
        onAdded();
      },
      onError: (error) => {
        if (isReauthError(error)) signIn.refresh();
      },
    },
  });
  if (!signIn.loading && !signIn.fresh) return <ReauthNotice action="add an address" />;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    add.mutate({ data: { email: email.trim(), note: note.trim() } });
  };
  const errors = fieldErrors(add.error);
  return (
    <form onSubmit={submit} aria-label="Add to the allowlist" className="space-y-2">
      <div className="flex flex-wrap gap-2">
        <input
          className={`${inputClass} max-w-xs`}
          type="email"
          aria-label="Email address"
          placeholder="name@example.org"
          value={email}
          required
          onChange={(e) => setEmail(e.target.value)}
        />
        <input
          className={`${inputClass} max-w-xs`}
          aria-label="Note"
          placeholder="Note (optional)"
          value={note}
          maxLength={255}
          onChange={(e) => setNote(e.target.value)}
        />
        <Button type="submit" variant="primary" disabled={add.isPending || !email.trim()}>
          Add
        </Button>
      </div>
      {errors.email && <p className="text-xs text-red-700">{errors.email}</p>}
      {add.isError && !errors.email && !isReauthError(add.error) && (
        <MutationError error={add.error} what="the address" />
      )}
    </form>
  );
}

function Accounts() {
  const accounts = useListAdminAccounts();
  return (
    <Section title="Accounts without a person">
      <p className="mb-2 text-sm text-slate-600">
        Link a new account to the person you already put on trips, so they see those trips.
      </p>
      <QueryState query={accounts} what="the accounts">
        {(rows) => {
          const unlinked = rows.filter((a) => a.person_id === null && a.is_active);
          return unlinked.length === 0 ? (
            <p className="text-sm text-slate-600">Every account has its person.</p>
          ) : (
            <ul className="divide-y rounded border">
              {unlinked.map((account) => (
                <AccountRow key={account.id} account={account} />
              ))}
            </ul>
          );
        }}
      </QueryState>
    </Section>
  );
}

function AccountRow({ account }: { account: AdminAccountOut }) {
  const persons = useListPersons();
  const queryClient = useQueryClient();
  const signIn = useFreshSignIn();
  const [personId, setPersonId] = useState("");
  const link = useLinkAccountPerson({
    mutation: {
      onSuccess: () => queryClient.invalidateQueries({ queryKey: getListAdminAccountsQueryKey() }),
      onError: (error) => {
        if (isReauthError(error)) signIn.refresh();
      },
    },
  });
  const candidates = (persons.data ?? []).filter((p) => !p.has_account);
  const label = account.display_name || account.email;
  return (
    <li className="space-y-1 p-2 text-sm">
      <div>
        <span className="font-medium">{label}</span>{" "}
        <span className="text-slate-600">
          {account.email} · since {when(account.created_at)}
        </span>
      </div>
      {!signIn.loading && !signIn.fresh ? (
        <ReauthNotice action="link an account" />
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          <select
            className={`${inputClass} max-w-xs`}
            aria-label={`Person for ${label}`}
            value={personId}
            onChange={(e) => setPersonId(e.target.value)}
          >
            <option value="">Choose the person…</option>
            {candidates.map((p) => (
              <option key={p.id} value={p.id}>
                {p.display_name}
              </option>
            ))}
          </select>
          <Button
            variant="primary"
            disabled={!personId || link.isPending}
            onClick={() =>
              link.mutate({ userId: account.id, data: { person_id: Number(personId) } })
            }
          >
            Link
          </Button>
          {link.isError && !isReauthError(link.error) && (
            <span className="text-red-700">{errorMessage(link.error, "the link")}</span>
          )}
        </div>
      )}
    </li>
  );
}
