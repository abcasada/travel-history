import { useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router";
import {
  type AccessRequestOut,
  getGetAccessRequestQueryKey,
  getListAccessRequestsQueryKey,
  useApproveAccessRequest,
  useGetAccessRequest,
  useRejectAccessRequest,
} from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { Button } from "../ui/form";
import { MutationError, QueryState } from "../ui/QueryState";
import { adminPaths, STATUS_LABELS } from "./AdminPage";
import { ReauthNotice } from "./ReauthNotice";
import { isReauthError, useFreshSignIn } from "./reauth";

/** `/admin/requests/:requestId`: where the Admin's email (and, from item 37, the push
 * notification) leads. Approve and Reject need a sign-in at most five minutes old; nothing
 * happens by opening the page (auth.md §7.3). */
export function AccessRequestPage() {
  const me = useMe();
  const requestId = Number(useParams().requestId);
  const request = useGetAccessRequest(requestId, { query: { enabled: me.role === "admin" } });
  if (me.role !== "admin") {
    return <p className="p-4 text-sm text-slate-600">Only the Admin sees this page.</p>;
  }
  return (
    <div className="space-y-3 p-4">
      <Link to={adminPaths.home} className="text-sm text-blue-700 underline">
        All requests
      </Link>
      <QueryState query={request} what="request">
        {(row) => <RequestDetail request={row} />}
      </QueryState>
    </div>
  );
}

function RequestDetail({ request }: { request: AccessRequestOut }) {
  return (
    <>
      <h2 className="text-lg font-semibold">Request from {request.name}</h2>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-3 gap-y-1 text-sm">
        <dt className="text-slate-600">Email</dt>
        <dd className="break-all">{request.email}</dd>
        <dt className="text-slate-600">Relationship</dt>
        <dd>{request.relationship}</dd>
        <dt className="text-slate-600">Note</dt>
        <dd className="whitespace-pre-wrap">{request.note || "—"}</dd>
        <dt className="text-slate-600">Sent</dt>
        <dd>{new Date(request.created_at).toLocaleString()}</dd>
        <dt className="text-slate-600">Status</dt>
        <dd>{STATUS_LABELS[request.status] ?? request.status}</dd>
      </dl>
      {request.has_account && (
        <p className="text-sm text-amber-800">An account with this email exists already.</p>
      )}
      {request.same_email_requests > 0 && (
        <p className="text-sm text-slate-600">
          This address sent {request.same_email_requests} other request
          {request.same_email_requests === 1 ? "" : "s"}.
        </p>
      )}
      {request.status === "pending" ? <Decide request={request} /> : <Decided request={request} />}
    </>
  );
}

function Decide({ request }: { request: AccessRequestOut }) {
  const signIn = useFreshSignIn();
  const queryClient = useQueryClient();
  const options = {
    mutation: {
      onSuccess: (row: AccessRequestOut) => {
        queryClient.setQueryData(getGetAccessRequestQueryKey(request.id), row);
        void queryClient.invalidateQueries({ queryKey: getListAccessRequestsQueryKey() });
      },
      onError: (error: unknown) => {
        if (isReauthError(error)) signIn.refresh();
      },
    },
  };
  const approve = useApproveAccessRequest(options);
  const reject = useRejectAccessRequest(options);
  if (signIn.loading) return null;
  if (!signIn.fresh) return <ReauthNotice action="approve or reject" />;
  const busy = approve.isPending || reject.isPending;
  const failed = [approve, reject].find((m) => m.isError && !isReauthError(m.error));
  return (
    <div className="space-y-2">
      <p className="text-sm text-slate-600">
        Approving asks the sign-in service for an account for them and emails them how to sign in.
        Rejecting sends nothing.
      </p>
      <div className="flex gap-2">
        <Button
          variant="primary"
          disabled={busy}
          onClick={() => approve.mutate({ requestId: request.id })}
        >
          Approve
        </Button>
        <Button
          variant="danger"
          disabled={busy}
          onClick={() => {
            if (window.confirm(`Reject the request from ${request.name}?`)) {
              reject.mutate({ requestId: request.id });
            }
          }}
        >
          Reject
        </Button>
      </div>
      {failed && <MutationError error={failed.error} what="request" />}
    </div>
  );
}

function Decided({ request }: { request: AccessRequestOut }) {
  const how = request.decision_source === "allowlist" ? " (allowlisted address)" : "";
  return (
    <div className="space-y-2 text-sm">
      <p>
        {STATUS_LABELS[request.status]} by {request.decided_by ?? "an Admin"}
        {how}
        {request.decided_at && ` on ${new Date(request.decided_at).toLocaleString()}`}.
      </p>
      {request.status === "approved" && <NextSteps request={request} />}
    </div>
  );
}

function NextSteps({ request }: { request: AccessRequestOut }) {
  if (request.provisioner === "stub") {
    return (
      <p className="text-slate-600" role="status">
        Development: the provisioner stub recorded the call ({request.idp_reference}); no account
        was made. Sign in at the test provider instead.
      </p>
    );
  }
  return (
    <div className="rounded border p-3">
      <p className="mb-1 font-medium">Next, in Authentik</p>
      <ol className="list-decimal space-y-1 pl-5">
        <li>
          Create an invitation for {request.name} ({request.email}) in the invitation enrollment
          flow; it adds them to the group travel-users.
        </li>
        <li>Send them the invitation link. They set up a passkey or an authenticator app.</li>
        <li>
          After their first sign-in, link their account to their person on the{" "}
          <Link to={adminPaths.home} className="text-blue-700 underline">
            access requests page
          </Link>
          , if they are already on trips.
        </li>
      </ol>
    </div>
  );
}
