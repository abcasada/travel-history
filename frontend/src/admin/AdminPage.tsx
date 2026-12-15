import { useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { Link } from "react-router";
import { errorMessage, fieldErrors } from "../api/errors";
import {
  type AccessRequestOut,
  type AdminAccountOut,
  getListAdminAccountsQueryKey,
  getListAllowlistQueryKey,
  getListInvitesQueryKey,
  type InviteCreatedOut,
  type InviteOut,
  useAddAllowlistEntry,
  useCreateInvite,
  useGetAdminSession,
  useLinkAccountPerson,
  useListAccessRequests,
  useListAdminAccounts,
  useListAllowlist,
  useListInvites,
  useListPersons,
  useRemoveAllowlistEntry,
  useRevokeInvite,
} from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { useUnsavedInput } from "../auth/unsaved";
import { personLabel } from "../people/label";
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

/** `/admin` (the Admin only): requests to join, the allowlist, personal invite links, and new
 * accounts to link to the person already on their trips (auth.md §7.3). */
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
      <Invites />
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

export const INVITE_STATUS_LABELS: Record<string, string> = {
  open: "Not used yet",
  used: "Used",
  expired: "Expired",
};

const INVITE_DAYS = [7, 14, 30, 60];

function Invites() {
  const invites = useListInvites();
  const session = useGetAdminSession();
  const queryClient = useQueryClient();
  const refresh = () => queryClient.invalidateQueries({ queryKey: getListInvitesQueryKey() });
  const revoke = useRevokeInvite({ mutation: { onSuccess: refresh } });
  const [created, setCreated] = useState<InviteCreatedOut | null>(null);
  return (
    <Section title="Invite links">
      <p className="mb-2 text-sm text-slate-600">
        A personal link (or QR code) opens the request form already filled in. Sending it approves
        the request without asking you, once; the link stops working after that or when it expires.
      </p>
      {session.data?.request_access === false && (
        <p className="mb-2 rounded border border-amber-300 bg-amber-50 p-2 text-sm" role="note">
          Request access is off on this server, so invite links answer "not found" until it is
          turned on (docs/go-live.md).
        </p>
      )}
      <QueryState query={invites} what="the invites">
        {(rows) => (
          <ul className="mb-2 divide-y rounded border">
            {rows.length === 0 && <li className="p-2 text-sm text-slate-600">None yet.</li>}
            {rows.map((invite) => (
              <InviteRow
                key={invite.id}
                invite={invite}
                busy={revoke.isPending}
                onRevoke={() => revoke.mutate({ inviteId: invite.id })}
              />
            ))}
          </ul>
        )}
      </QueryState>
      {revoke.isError && <MutationError error={revoke.error} what="the invite" />}
      {created ? (
        <NewInvite created={created} onDone={() => setCreated(null)} />
      ) : (
        <InviteForm
          onCreated={(value) => {
            setCreated(value);
            void refresh();
          }}
        />
      )}
    </Section>
  );
}

function InviteRow({
  invite,
  busy,
  onRevoke,
}: {
  invite: InviteOut;
  busy: boolean;
  onRevoke: () => void;
}) {
  return (
    <li className="flex items-center justify-between gap-2 p-2 text-sm">
      <span>
        <span className="font-medium">{invite.name}</span>
        {invite.email && <span className="text-slate-600"> · {invite.email}</span>}{" "}
        <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs">
          {INVITE_STATUS_LABELS[invite.status] ?? invite.status}
        </span>{" "}
        <span className="text-slate-600">
          {invite.status === "used" && invite.used_at
            ? `used ${when(invite.used_at)}`
            : `until ${when(invite.expires_at)}`}
        </span>
        {invite.request_id !== null && (
          <>
            {" "}
            <Link to={adminPaths.request(invite.request_id)} className="text-blue-800">
              the request
            </Link>
          </>
        )}
      </span>
      {invite.status !== "used" && (
        <Button
          variant="link"
          aria-label={`Revoke the invite for ${invite.name}`}
          disabled={busy}
          onClick={onRevoke}
        >
          {invite.status === "open" ? "Revoke" : "Remove"}
        </Button>
      )}
    </li>
  );
}

function InviteForm({ onCreated }: { onCreated: (created: InviteCreatedOut) => void }) {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [relationship, setRelationship] = useState("");
  const [days, setDays] = useState("14");
  const signIn = useFreshSignIn();
  useUnsavedInput(name.trim() !== "" || email.trim() !== "");
  const create = useCreateInvite({
    mutation: {
      onSuccess: (value) => {
        setName("");
        setEmail("");
        setRelationship("");
        onCreated(value);
      },
      onError: (error) => {
        if (isReauthError(error)) signIn.refresh();
      },
    },
  });
  if (!signIn.loading && !signIn.fresh) return <ReauthNotice action="make an invite link" />;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    create.mutate({
      data: {
        name: name.trim(),
        email: email.trim() || null,
        relationship: relationship.trim(),
        days: Number(days),
      },
    });
  };
  const errors = fieldErrors(create.error);
  return (
    <form onSubmit={submit} aria-label="New invite link" className="space-y-2">
      <div className="flex flex-wrap gap-2">
        <input
          className={`${inputClass} max-w-xs`}
          aria-label="Their name"
          placeholder="Their name"
          value={name}
          required
          maxLength={150}
          onChange={(e) => setName(e.target.value)}
        />
        <input
          className={`${inputClass} max-w-xs`}
          type="email"
          aria-label="Their email (optional)"
          placeholder="Email (optional; fixes the address)"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
        <input
          className={`${inputClass} max-w-xs`}
          aria-label="How they know the family (optional)"
          placeholder="How they know the family (optional)"
          value={relationship}
          maxLength={150}
          onChange={(e) => setRelationship(e.target.value)}
        />
        <select
          className={`${inputClass} max-w-[10rem]`}
          aria-label="Works for"
          value={days}
          onChange={(e) => setDays(e.target.value)}
        >
          {INVITE_DAYS.map((d) => (
            <option key={d} value={d}>
              {d} days
            </option>
          ))}
        </select>
        <Button type="submit" variant="primary" disabled={create.isPending || !name.trim()}>
          Make a link
        </Button>
      </div>
      {errors.email && <p className="text-xs text-red-700">{errors.email}</p>}
      {create.isError && !errors.email && !isReauthError(create.error) && (
        <MutationError error={create.error} what="the invite" />
      )}
    </form>
  );
}

/** The link and its QR code, shown once (only the token's hash is stored). */
function NewInvite({ created, onDone }: { created: InviteCreatedOut; onDone: () => void }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(created.url);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };
  return (
    <section
      className="space-y-2 rounded border border-amber-400 bg-amber-50 p-3"
      aria-label="The new invite link"
    >
      <p className="text-sm font-medium text-amber-900">
        The link for {created.invite.name} is shown only now. Send it to them, or let them scan the
        code; anyone with it can use it once.
      </p>
      <img src={created.qr} alt="Invite QR code" className="h-56 w-56 bg-white" />
      <div className="flex flex-wrap items-center gap-2">
        <input
          readOnly
          aria-label="Invite link"
          className={`${inputClass} max-w-md font-mono text-xs`}
          value={created.url}
          onFocus={(e) => e.target.select()}
        />
        <Button onClick={() => void copy()}>{copied ? "Copied" : "Copy"}</Button>
      </div>
      <Button variant="primary" onClick={onDone}>
        Done
      </Button>
    </section>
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
                {personLabel(p)}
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
