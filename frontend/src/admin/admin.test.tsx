import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { vi } from "vitest";
import { AuthGate } from "../auth/AuthGate";
import { type Route as FetchRoute, ME, stubFetch } from "../test/fetch";
import { AccessRequestPage } from "./AccessRequestPage";
import { AdminPage, sortRequests } from "./AdminPage";
import { REAUTH_DETAIL, reauthUrl } from "./reauth";

const ADMIN = { ...ME, id: 9, role: "admin", display_name: "Synthetic Admin" };
const FRESH = {
  fresh_until: new Date(Date.now() + 240_000).toISOString(),
  reauth_max_age: 300,
  request_access: true,
};
const STALE = { fresh_until: null, reauth_max_age: 300, request_access: true };

const PENDING = {
  id: 5,
  name: "Synthetic Cousin",
  email: "cousin@example.test",
  relationship: "cousin",
  note: "SYNTHETIC note",
  status: "pending",
  created_at: "2026-12-01T10:00:00Z",
  decided_at: null,
  decided_by: null,
  decision_source: "",
  provisioner: "",
  idp_reference: "",
  has_account: false,
  same_email_requests: 0,
};
const REJECTED = { ...PENDING, id: 4, name: "Old Request", status: "rejected" };

function renderAt(path: string, routes: FetchRoute[], me = ADMIN) {
  const fetchMock = stubFetch([{ path: "/api/v1/me", body: me }, ...routes]);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <AuthGate>
          <Routes>
            <Route path="/admin" element={<AdminPage />} />
            <Route path="/admin/requests/:requestId" element={<AccessRequestPage />} />
          </Routes>
        </AuthGate>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return fetchMock;
}

const posts = (fetchMock: ReturnType<typeof stubFetch>) =>
  fetchMock.mock.calls
    .filter(([, init]) => init?.method && init.method !== "GET")
    .map(([url, init]) => `${init?.method} ${new URL(String(url), "http://localhost").pathname}`);

const INVITE = {
  id: 7,
  name: "Synthetic Aunt",
  email: "aunt@example.test",
  relationship: "aunt",
  status: "open",
  created_at: "2026-12-01T10:00:00Z",
  created_by: "Synthetic Admin",
  expires_at: "2026-12-15T10:00:00Z",
  used_at: null,
  request_id: null,
};
const USED_INVITE = {
  ...INVITE,
  id: 6,
  name: "Synthetic Uncle",
  status: "used",
  used_at: "2026-12-02T10:00:00Z",
  request_id: 5,
};

const ADMIN_LISTS: FetchRoute[] = [
  { path: "/api/v1/admin/access-requests", body: [REJECTED, PENDING] },
  { path: "/api/v1/admin/allowlist", body: [] },
  { path: "/api/v1/admin/invites", body: [INVITE, USED_INVITE] },
  {
    path: "/api/v1/admin/users",
    body: [
      {
        id: 21,
        display_name: "New Member",
        email: "new@example.test",
        role: "member",
        is_active: true,
        created_at: "2026-12-02T10:00:00Z",
        person_id: null,
        person_name: null,
      },
    ],
  },
  {
    path: "/api/v1/persons",
    body: [
      {
        id: 31,
        display_name: "Toddler",
        visibility: "family",
        is_me: false,
        has_account: false,
        can_edit: true,
        manages: true,
      },
      {
        id: 32,
        display_name: "Taken",
        visibility: "family",
        is_me: false,
        has_account: true,
        can_edit: true,
        manages: false,
      },
    ],
  },
];

test("waiting requests come first", () => {
  expect(sortRequests([REJECTED, PENDING]).map((r) => r.id)).toEqual([5, 4]);
});

test("the admin page lists requests, the allowlist and accounts to link", async () => {
  renderAt("/admin", [...ADMIN_LISTS, { path: "/api/v1/admin/session", body: FRESH }]);
  const requests = await screen.findByRole("region", { name: "Requests to join" });
  const links = await within(requests).findAllByRole("link");
  expect(links.map((l) => l.textContent)).toEqual(["Synthetic Cousin", "Old Request"]);
  expect(links[0]).toHaveAttribute("href", "/admin/requests/5");
  const accounts = screen.getByRole("region", { name: "Accounts without a person" });
  const picker = await within(accounts).findByLabelText("Person for New Member");
  await within(picker).findByRole("option", { name: "Toddler" });
  // Only people without an account can be linked.
  expect(
    within(picker)
      .getAllByRole("option")
      .map((o) => o.textContent),
  ).toEqual(["Choose the person…", "Toddler"]);
});

test("linking an account sends the chosen person", async () => {
  const fetchMock = renderAt("/admin", [
    ...ADMIN_LISTS,
    { path: "/api/v1/admin/session", body: FRESH },
    { method: "PUT", path: "/api/v1/admin/users/21/person", body: {} },
  ]);
  await screen.findByRole("option", { name: "Toddler" });
  await userEvent.selectOptions(screen.getByLabelText("Person for New Member"), "31");
  await userEvent.click(screen.getByRole("button", { name: "Link" }));
  await waitFor(() => expect(posts(fetchMock)).toEqual(["PUT /api/v1/admin/users/21/person"]));
  const put = fetchMock.mock.calls.find(([, init]) => init?.method === "PUT");
  expect(JSON.parse(String(put?.[1]?.body))).toEqual({ person_id: 31 });
});

test("without a fresh sign-in the page offers signing in again, not the decisions", async () => {
  renderAt("/admin", [...ADMIN_LISTS, { path: "/api/v1/admin/session", body: STALE }]);
  const notices = await screen.findAllByRole("note");
  expect(notices.length).toBeGreaterThan(0);
  expect(screen.queryByRole("button", { name: "Add" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Link" })).not.toBeInTheDocument();
  expect(screen.getAllByRole("link", { name: "Sign in again" })[0]).toHaveAttribute(
    "href",
    reauthUrl(),
  );
});

test("adding an address to the allowlist", async () => {
  const fetchMock = renderAt("/admin", [
    ...ADMIN_LISTS,
    { path: "/api/v1/admin/session", body: FRESH },
    { method: "POST", path: "/api/v1/admin/allowlist", status: 201, body: {} },
  ]);
  await userEvent.type(await screen.findByLabelText("Email address"), "aunt@example.test");
  await userEvent.click(screen.getByRole("button", { name: "Add" }));
  await waitFor(() => expect(posts(fetchMock)).toEqual(["POST /api/v1/admin/allowlist"]));
});

test("members don't get the admin pages", async () => {
  const fetchMock = renderAt("/admin/requests/5", [], ME);
  expect(await screen.findByText("Only the Admin sees this page.")).toBeInTheDocument();
  expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/admin/"))).toBe(false);
});

test("opening a request decides nothing; Approve does, once signed in again", async () => {
  const fetchMock = renderAt("/admin/requests/5", [
    { path: "/api/v1/admin/access-requests/5", body: PENDING },
    { path: "/api/v1/admin/session", body: FRESH },
    {
      method: "POST",
      path: "/api/v1/admin/access-requests/5/approve",
      body: {
        ...PENDING,
        status: "approved",
        provisioner: "manual",
        decided_by: "Synthetic Admin",
        decision_source: "admin",
        decided_at: "2026-12-03T10:00:00Z",
      },
    },
  ]);
  expect(
    await screen.findByRole("heading", { name: "Request from Synthetic Cousin" }),
  ).toBeInTheDocument();
  expect(screen.getByText("SYNTHETIC note")).toBeInTheDocument();
  expect(posts(fetchMock)).toEqual([]);
  await userEvent.click(await screen.findByRole("button", { name: "Approve" }));
  expect(await screen.findByText(/Approved by Synthetic Admin/)).toBeInTheDocument();
  expect(screen.getByText("Next, in Authentik")).toBeInTheDocument();
  expect(posts(fetchMock)).toEqual(["POST /api/v1/admin/access-requests/5/approve"]);
});

test("a stale sign-in shows the re-auth link instead of the buttons", async () => {
  renderAt("/admin/requests/5", [
    { path: "/api/v1/admin/access-requests/5", body: PENDING },
    { path: "/api/v1/admin/session", body: STALE },
  ]);
  expect(await screen.findByRole("link", { name: "Sign in again" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
});

test("a refusal for a stale sign-in asks again for the session", async () => {
  let fresh = true;
  const fetchMock = renderAt("/admin/requests/5", [
    { path: "/api/v1/admin/access-requests/5", body: PENDING },
    { path: "/api/v1/admin/session", body: () => (fresh ? FRESH : STALE) },
    {
      method: "POST",
      path: "/api/v1/admin/access-requests/5/reject",
      status: 403,
      body: { detail: REAUTH_DETAIL },
    },
  ]);
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const reject = await screen.findByRole("button", { name: "Reject" });
  fresh = false;
  await userEvent.click(reject);
  expect(await screen.findByRole("link", { name: "Sign in again" })).toBeInTheDocument();
  expect(posts(fetchMock)).toEqual(["POST /api/v1/admin/access-requests/5/reject"]);
});

test("the stub's record shows on an approved request in development", async () => {
  renderAt("/admin/requests/5", [
    {
      path: "/api/v1/admin/access-requests/5",
      body: {
        ...PENDING,
        status: "approved",
        provisioner: "stub",
        idp_reference: "stub-5",
        decided_by: "Synthetic Admin",
        decision_source: "allowlist",
        decided_at: "2026-12-03T10:00:00Z",
      },
    },
    { path: "/api/v1/admin/session", body: STALE },
  ]);
  expect(await screen.findByText(/stub recorded the call \(stub-5\)/)).toBeInTheDocument();
  expect(screen.getByText(/allowlisted address/)).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Sign in again" })).not.toBeInTheDocument();
});

test("invite links: the list, revoking an unused one, and the used one kept", async () => {
  const fetchMock = renderAt("/admin", [
    ...ADMIN_LISTS,
    { path: "/api/v1/admin/session", body: FRESH },
    { method: "DELETE", path: "/api/v1/admin/invites/7", status: 204 },
  ]);
  const section = await screen.findByRole("region", { name: "Invite links" });
  expect(await within(section).findByText("Synthetic Aunt")).toBeInTheDocument();
  expect(within(section).getByText("Not used yet")).toBeInTheDocument();
  expect(within(section).getByText("Used")).toBeInTheDocument();
  expect(within(section).getByRole("link", { name: "the request" })).toHaveAttribute(
    "href",
    "/admin/requests/5",
  );
  // A used invite stays for the record: nothing to revoke.
  expect(
    within(section).queryByRole("button", { name: "Revoke the invite for Synthetic Uncle" }),
  ).not.toBeInTheDocument();
  await userEvent.click(
    within(section).getByRole("button", { name: "Revoke the invite for Synthetic Aunt" }),
  );
  await waitFor(() => expect(posts(fetchMock)).toEqual(["DELETE /api/v1/admin/invites/7"]));
});

test("making an invite link shows the link and its QR code once", async () => {
  const fetchMock = renderAt("/admin", [
    ...ADMIN_LISTS,
    { path: "/api/v1/admin/session", body: FRESH },
    {
      method: "POST",
      path: "/api/v1/admin/invites",
      status: 201,
      body: {
        invite: { ...INVITE, id: 8, name: "Synthetic Niece", email: "" },
        url: "https://travel.example.org/invite/inv_SYNTHETIC",
        qr: "data:image/svg+xml;base64,PHN2Zy8+",
      },
    },
  ]);
  const form = await screen.findByRole("form", { name: "New invite link" });
  await userEvent.type(within(form).getByLabelText("Their name"), "Synthetic Niece");
  await userEvent.selectOptions(within(form).getByLabelText("Works for"), "30");
  await userEvent.click(within(form).getByRole("button", { name: "Make a link" }));
  await waitFor(() => expect(posts(fetchMock)).toEqual(["POST /api/v1/admin/invites"]));
  const post = fetchMock.mock.calls.find(([, init]) => init?.method === "POST");
  // No address: null, not "" (the server would refuse an empty address).
  expect(JSON.parse(String(post?.[1]?.body))).toEqual({
    name: "Synthetic Niece",
    email: null,
    relationship: "",
    days: 30,
  });
  const shown = await screen.findByRole("region", { name: "The new invite link" });
  expect(within(shown).getByLabelText("Invite link")).toHaveValue(
    "https://travel.example.org/invite/inv_SYNTHETIC",
  );
  expect(within(shown).getByAltText("Invite QR code")).toHaveAttribute(
    "src",
    "data:image/svg+xml;base64,PHN2Zy8+",
  );
  await userEvent.click(within(shown).getByRole("button", { name: "Done" }));
  expect(screen.queryByRole("region", { name: "The new invite link" })).not.toBeInTheDocument();
  expect(screen.getByRole("form", { name: "New invite link" })).toBeInTheDocument();
});

test("invite links say when request access is off", async () => {
  renderAt("/admin", [
    ...ADMIN_LISTS,
    { path: "/api/v1/admin/session", body: { ...STALE, request_access: false } },
  ]);
  const section = await screen.findByRole("region", { name: "Invite links" });
  expect(await within(section).findByText(/Request access is off/)).toBeInTheDocument();
  // Making one needs a fresh sign-in, like every decision.
  expect(within(section).queryByRole("button", { name: "Make a link" })).not.toBeInTheDocument();
});
