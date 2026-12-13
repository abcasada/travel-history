import { useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import {
  getListUploadTokensQueryKey,
  type UploadTokenCreatedOut,
  type UploadTokenOut,
  useCreateUploadToken,
  useListUploadTokens,
  useRevokeUploadToken,
} from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { useUnsavedInput } from "../auth/unsaved";

function when(value: string | null) {
  return value ? new Date(value).toLocaleString() : "never";
}

/** Upload devices (D-290, D-390, D-430): the companion app on a phone sends photos to trips with
 * a token of its own, shown once, that also lists those trips for its picker, and, only if asked
 * for at pairing, uploads Google Timeline exports (docs/companion-upload.md). */
export function UploadDevicesPage() {
  const me = useMe();
  const queryClient = useQueryClient();
  const tokens = useListUploadTokens();
  const [created, setCreated] = useState<UploadTokenCreatedOut | null>(null);
  const refresh = () => queryClient.invalidateQueries({ queryKey: getListUploadTokensQueryKey() });
  const revoke = useRevokeUploadToken({ mutation: { onSuccess: refresh } });
  const canCreate = me.role !== "viewer";

  return (
    <div className="space-y-4 p-4">
      <div>
        <h2 className="text-lg font-semibold">Upload devices</h2>
        <p className="text-sm text-slate-600">
          The companion app on your phone sends photos to your trips with a token of its own. The
          token can upload photos to trips you can add photos to, check on those uploads, and list
          those trips by name and dates for the app's trip picker. If you allow it when adding the
          device, it can also upload Timeline exports into your location history and see how those
          imports went. It can't read anything else about your trips, nor your photos or history.
          Revoking it stops the device at once, uploads in progress included.
        </p>
      </div>

      {created ? (
        <NewToken created={created} onDone={() => setCreated(null)} />
      ) : canCreate ? (
        <CreateForm
          onCreated={(result) => {
            setCreated(result);
            refresh();
          }}
        />
      ) : (
        <p className="text-sm text-slate-600">Viewers don't add photos.</p>
      )}

      <section>
        <h3 className="mb-2 font-medium">Your devices</h3>
        {tokens.isPending && <p className="text-sm text-slate-600">Loading…</p>}
        {tokens.isError && <p className="text-sm text-red-700">Couldn't load your devices.</p>}
        {tokens.data?.length === 0 && <p className="text-sm text-slate-600">None yet.</p>}
        <ul className="divide-y rounded border">
          {tokens.data?.map((token) => (
            <DeviceRow
              key={token.id}
              token={token}
              canRevoke={canCreate}
              busy={revoke.isPending}
              onRevoke={() => {
                const question = `Revoke "${token.name}"? It stops uploading at once, photos still on their way included, and this can't be undone.`;
                if (window.confirm(question)) revoke.mutate({ tokenId: token.id });
              }}
            />
          ))}
        </ul>
      </section>
    </div>
  );
}

function CreateForm({ onCreated }: { onCreated: (result: UploadTokenCreatedOut) => void }) {
  const [name, setName] = useState("");
  const [imports, setImports] = useState(false);
  useUnsavedInput(name.trim() !== "");
  const create = useCreateUploadToken({ mutation: { onSuccess: onCreated } });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    create.mutate({ data: { name: name.trim(), imports } });
  };
  return (
    <form onSubmit={submit} className="space-y-2 rounded border p-3">
      <h3 className="font-medium">Add a device</h3>
      <label className="block text-sm">
        Name
        <input
          className="mt-1 block w-full rounded border px-2 py-1"
          value={name}
          maxLength={100}
          required
          placeholder="e.g. My phone"
          onChange={(e) => setName(e.target.value)}
        />
      </label>
      <label className="flex items-start gap-2 text-sm">
        <input
          type="checkbox"
          className="mt-1"
          checked={imports}
          onChange={(e) => setImports(e.target.checked)}
        />
        <span>
          Also allow Timeline uploads from this device. It adds whole Google Timeline exports to
          your location history, so leave it off unless you export Timeline on this phone.
        </span>
      </label>
      {create.isError && <p className="text-sm text-red-700">Couldn't create the token.</p>}
      <button
        type="submit"
        className="rounded-md bg-blue-700 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50"
        disabled={create.isPending || name.trim() === ""}
      >
        Create token
      </button>
    </form>
  );
}

/** Everything that contains the token, shown once. Leaving the page discards it. */
function NewToken({ created, onDone }: { created: UploadTokenCreatedOut; onDone: () => void }) {
  return (
    <section className="space-y-3 rounded border border-amber-400 bg-amber-50 p-3">
      <h3 className="font-medium">Pair {created.device.name}</h3>
      <p className="text-sm font-medium text-amber-900">
        This is the only time the token is shown. Pair the app now; if you lose it, revoke this
        device and add it again. Don't share screenshots of this page.
      </p>
      <div className="space-y-1">
        <p className="text-sm">Scan this in the companion app, or open the link on the phone:</p>
        <img src={created.pair_qr} alt="Pairing QR code" className="h-56 w-56 bg-white" />
        <a className="text-sm text-blue-800 underline" href={created.pair_link}>
          Open in the companion app
        </a>
      </div>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-3 gap-y-1 text-sm">
        <dt className="text-slate-600">Server</dt>
        <dd className="break-all font-mono">{created.server}</dd>
        <dt className="text-slate-600">Token</dt>
        <dd>
          <input
            readOnly
            aria-label="Token"
            className="w-full rounded border bg-white px-2 py-1 font-mono text-xs"
            value={created.token}
            onFocus={(e) => e.target.select()}
          />
        </dd>
      </dl>
      <button
        type="button"
        className="rounded-md bg-blue-700 px-3 py-1.5 text-sm font-medium text-white"
        onClick={onDone}
      >
        Done, hide the token
      </button>
    </section>
  );
}

function DeviceRow({
  token,
  canRevoke,
  busy,
  onRevoke,
}: {
  token: UploadTokenOut;
  canRevoke: boolean;
  busy: boolean;
  onRevoke: () => void;
}) {
  const revoked = token.revoked_at !== null;
  return (
    <li className="flex items-start justify-between gap-3 p-2 text-sm">
      <div>
        <div className="font-medium">
          {token.name}{" "}
          <span className="font-normal text-slate-600">
            · <span className="font-mono">{token.token_prefix}…</span>
          </span>
        </div>
        <div className="text-slate-600">
          {revoked
            ? `Revoked ${when(token.revoked_at)}`
            : `Added ${when(token.created_at)} · last used ${when(token.last_used_at)}`}
        </div>
        {!revoked && <div className="text-slate-600">{scopeSentence(token.scopes)}</div>}
      </div>
      {!revoked && canRevoke && (
        <button
          type="button"
          className="rounded border px-2 py-1 hover:bg-slate-100 disabled:opacity-50"
          disabled={busy}
          onClick={onRevoke}
        >
          Revoke
        </button>
      )}
    </li>
  );
}

/** What the device may do (D-390, D-430). A pairing made before the trip list keeps photos
 * only: a scope is widened by adding the device again, never in place. */
export function scopeSentence(scopes: string[]): string {
  const base = scopes.includes("trips_read")
    ? "Can upload photos and list the trips you can add photos to"
    : "Can upload photos only; add the device again for the trip list in the app";
  return scopes.includes("imports") ? `${base}; can upload Timeline exports` : base;
}
