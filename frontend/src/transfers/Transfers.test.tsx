import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { MeOut, TransferOfferOut, TransfersOut } from "../api/generated";
import { ME } from "../test/fetch";
import { lastBody, renderAt } from "../test/render";
import { ACCESS, EMPTY_MAP, makeDetail, makeTrip } from "../test/trips";
import { EMPTY_SELECTION, useSelectionStore } from "../trips/selection";

const ALICE = { id: 2, display_name: "Synthetic Alice" };
const BOB = { id: 3, display_name: "Synthetic Bob" };

function offer(over: Partial<TransferOfferOut> = {}): TransferOfferOut {
  return {
    id: 1,
    batch: "b1",
    kind: "trip",
    object_id: 10,
    summary: { title: "Synthetic lake weekend", start_date: "2024-05-01", end_date: "2024-05-03" },
    from_user: ALICE,
    to_user: { id: ME.id, display_name: ME.display_name },
    incoming: true,
    status: "pending",
    created_at: "2026-12-01T10:00:00Z",
    expires_at: "2026-12-31T10:00:00Z",
    decided_at: null,
    can_accept: true,
    can_decline: true,
    can_withdraw: false,
    ...over,
  };
}

const RECIPIENTS = {
  path: "/api/v1/transfers/recipients",
  body: [
    { ...ALICE, has_person: true },
    { ...BOB, has_person: true },
  ],
};

const MAP = { path: "/api/v1/trips/map", body: EMPTY_MAP };

function transfers(body: Partial<TransfersOut>) {
  return {
    path: "/api/v1/transfers",
    body: { incoming: [], outgoing: [], can_receive: true, ...body },
  };
}

beforeEach(() => useSelectionStore.setState({ ...EMPTY_SELECTION, fitRequest: 0 }));

test("the Transfers page accepts a whole batch at once", async () => {
  const user = userEvent.setup();
  const batch = [
    offer(),
    offer({ id: 2, object_id: 11, summary: { title: "Synthetic coast drive" } }),
  ];
  const { fetchMock } = renderAt("/transfers", [
    MAP,
    transfers({ incoming: batch }),
    {
      method: "POST",
      path: "/api/v1/transfers/accept",
      body: { trips: [10, 11], vehicles: [], offers: [] },
    },
  ]);
  const group = await screen.findByRole("region", { name: "Offer" });
  expect(within(group).getByText("Synthetic Alice")).toBeInTheDocument();
  expect(within(group).getByText("Synthetic lake weekend")).toBeInTheDocument();
  // Not the recipient's to open yet: no link before they accept.
  expect(within(group).queryByRole("link", { name: "Synthetic lake weekend" })).toBeNull();
  await user.click(within(group).getByRole("button", { name: "Accept all" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/transfers/accept")).toEqual({ ids: [1, 2] }),
  );
});

test("one offer of a batch can be declined on its own", async () => {
  const user = userEvent.setup();
  const batch = [offer(), offer({ id: 2, object_id: 11, summary: { title: "Synthetic B" } })];
  const { fetchMock } = renderAt("/transfers", [
    MAP,
    transfers({ incoming: batch }),
    { method: "POST", path: "/api/v1/transfers/decline", body: [] },
  ]);
  const group = await screen.findByRole("region", { name: "Offer" });
  const line = within(group).getByText("Synthetic B").closest("li") as HTMLElement;
  await user.click(within(line).getByRole("button", { name: "Decline" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/transfers/decline")).toEqual({ ids: [2] }),
  );
});

test("own offers can be withdrawn; a Viewer is told they can't take offers over", async () => {
  const user = userEvent.setup();
  const mine = offer({
    id: 5,
    incoming: false,
    from_user: { id: ME.id, display_name: ME.display_name },
    to_user: BOB,
    can_accept: false,
    can_decline: false,
    can_withdraw: true,
  });
  const { fetchMock } = renderAt(
    "/transfers",
    [
      MAP,
      transfers({ incoming: [offer({ can_accept: false })], outgoing: [mine], can_receive: false }),
      { method: "POST", path: "/api/v1/transfers/withdraw", body: [] },
    ],
    { ...ME, role: "viewer" } as MeOut,
  );
  expect(await screen.findByText(/Viewers can't take over trips/)).toBeInTheDocument();
  const incoming = screen.getByRole("region", { name: "Offer" });
  expect(within(incoming).queryByRole("button", { name: "Accept" })).toBeNull();
  const outgoing = screen.getByRole("region", { name: "Your offer" });
  expect(within(outgoing).getByText("Synthetic Bob")).toBeInTheDocument();
  // The offerer still owns it, so the trip links to its page.
  expect(within(outgoing).getByRole("link", { name: "Synthetic lake weekend" })).toHaveAttribute(
    "href",
    "/trips/10",
  );
  await user.click(within(outgoing).getByRole("button", { name: "Withdraw" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/transfers/withdraw")).toEqual({ ids: [5] }),
  );
});

test("a trip page offers its owner's trip to someone", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt("/trips/10", [
    MAP,
    RECIPIENTS,
    { path: "/api/v1/trips/10", body: makeDetail({ id: 10, title: "Synthetic lake weekend" }) },
    { method: "POST", path: "/api/v1/transfers", body: { batch: "b9", offers: [] } },
    transfers({}),
  ]);
  await user.click(await screen.findByRole("button", { name: "Offer…" }));
  const form = screen.getByRole("form", { name: "Offer to someone" });
  expect(within(form).getByText(/Your private trip notes go with it/)).toBeInTheDocument();
  await user.selectOptions(within(form).getByLabelText("Who"), "Synthetic Bob");
  await user.click(within(form).getByRole("button", { name: "Offer" }));
  expect(await screen.findByText(/Nothing changes until they/)).toBeInTheDocument();
  expect(lastBody(fetchMock, "POST", "/api/v1/transfers")).toEqual({
    to_user: 3,
    trips: [10],
    vehicles: [],
  });
});

test("a trip page without the transfer flag shows no Offer button", async () => {
  renderAt("/trips/10", [
    MAP,
    { path: "/api/v1/trips/10", body: makeDetail({ id: 10, access: ACCESS.participant }) },
  ]);
  expect(await screen.findByRole("heading", { level: 2 })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Offer…" })).toBeNull();
});

test("a Viewer-owner's frozen trip can still be offered, and the form says why", async () => {
  const user = userEvent.setup();
  renderAt(
    "/trips/10",
    [
      MAP,
      RECIPIENTS,
      {
        path: "/api/v1/trips/10",
        body: makeDetail({ id: 10, access: { ...ACCESS.viewer, transfer: true } }),
      },
    ],
    { ...ME, role: "viewer" } as MeOut,
  );
  expect(await screen.findByText(/or you offer it to someone/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Offer…" }));
  expect(screen.getByText(/As a Viewer you can't change this trip/)).toBeInTheDocument();
});

test("the bulk bar offers the selected trips as one batch, leaving out others' trips", async () => {
  const user = userEvent.setup();
  const trips = [
    makeTrip({ id: 10, title: "Synthetic lake weekend" }),
    makeTrip({ id: 11, title: "Synthetic coast drive" }),
    makeTrip({ id: 12, title: "Synthetic shared trip", access: ACCESS.participant }),
  ];
  const { fetchMock } = renderAt("/trips", [
    MAP,
    RECIPIENTS,
    { path: "/api/v1/trips", body: { count: 3, items: trips } },
    { method: "POST", path: "/api/v1/transfers", body: { batch: "b9", offers: [] } },
    transfers({}),
  ]);
  await screen.findByRole("link", { name: /Synthetic lake weekend/ });
  await user.keyboard("jxjxjx");
  const bar = screen.getByRole("region", { name: "Selected trips" });
  await user.click(within(bar).getByRole("button", { name: "Offer…" }));
  const note = within(bar).getByRole("note", { name: "Can't take this change" });
  expect(note).toHaveTextContent("can't be offered");
  await user.click(within(note).getByRole("button", { name: "Leave them out" }));
  const form = within(bar).getByRole("form", { name: "Offer to someone" });
  expect(within(form).getByText(/Offer 2 trips to someone/)).toBeInTheDocument();
  await user.selectOptions(within(form).getByLabelText("Who"), "Synthetic Alice");
  await user.click(within(form).getByRole("button", { name: "Offer" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/transfers")).toEqual({
      to_user: 2,
      trips: [10, 11],
      vehicles: [],
    }),
  );
});

test("the first-login welcome shows offers waiting", async () => {
  renderAt(
    "/",
    [
      MAP,
      transfers({ incoming: [offer()] }),
      { path: "/api/v1/trips", body: { count: 0, items: [] } },
    ],
    { ...ME, onboarding_done_at: null } as MeOut,
  );
  const section = await screen.findByRole("region", { name: "Offered to you" });
  expect(within(section).getByText("Synthetic lake weekend")).toBeInTheDocument();
  expect(within(section).getByRole("button", { name: "Accept" })).toBeInTheDocument();
});

// --- The Admin's direct owner change (item 47, D-500) ------------------------------------------

const ADMIN_ME = { ...ME, role: "admin" } as MeOut;
const OWNERS = {
  path: "/api/v1/transfers/reassign/owners",
  body: [
    { ...ALICE, role: "member", has_person: true, is_me: false },
    { id: ME.id, display_name: "Synthetic Admin", role: "admin", has_person: true, is_me: true },
  ],
};

test("the Admin changes one trip's owner from its page, without an offer", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt(
    "/trips/10",
    [
      MAP,
      OWNERS,
      {
        path: "/api/v1/trips/10",
        body: makeDetail({ id: 10, access: { ...ACCESS.admin, reassign: true } }),
      },
      {
        method: "POST",
        path: "/api/v1/transfers/reassign",
        body: { trips: [10], unchanged: [], to_user: ALICE, offers_withdrawn: [] },
      },
    ],
    ADMIN_ME,
  );
  await user.click(await screen.findByRole("button", { name: "Change owner…" }));
  const form = screen.getByRole("form", { name: "Change owner" });
  expect(within(form).getByText(/without an offer to accept/)).toBeInTheDocument();
  await user.selectOptions(within(form).getByLabelText("New owner"), "Synthetic Alice (Member)");
  await user.click(within(form).getByRole("button", { name: "Change owner" }));
  expect(await screen.findByText(/1 trip now belongs to/)).toBeInTheDocument();
  expect(lastBody(fetchMock, "POST", "/api/v1/transfers/reassign")).toEqual({
    trips: [10],
    to_user: 2,
  });
});

test("only a trip whose block says reassign shows Change owner", async () => {
  renderAt(
    "/trips/10",
    [MAP, { path: "/api/v1/trips/10", body: makeDetail({ id: 10, access: ACCESS.owner }) }],
    ADMIN_ME,
  );
  expect(await screen.findByRole("heading", { level: 2 })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Change owner…" })).toBeNull();
});

test("the bulk bar's Change owner is the Admin's, for every selected trip at once", async () => {
  const user = userEvent.setup();
  const admin = { ...ACCESS.admin, reassign: true };
  const trips = [
    makeTrip({ id: 10, title: "Synthetic lake weekend", access: admin }),
    makeTrip({ id: 11, title: "Synthetic coast drive", access: admin }),
  ];
  const routes = [
    MAP,
    OWNERS,
    { path: "/api/v1/trips", body: { count: 2, items: trips } },
    {
      method: "POST",
      path: "/api/v1/transfers/reassign",
      body: { trips: [10], unchanged: [11], to_user: ALICE, offers_withdrawn: [] },
    },
    transfers({}),
  ];
  const { fetchMock } = renderAt("/trips", routes, ADMIN_ME);
  await screen.findByRole("link", { name: /Synthetic lake weekend/ });
  await user.keyboard("jxjx");
  const bar = screen.getByRole("region", { name: "Selected trips" });
  await user.click(within(bar).getByRole("button", { name: "Change owner…" }));
  const form = within(bar).getByRole("form", { name: "Change owner" });
  expect(within(form).getByText(/Change the owner of 2 trips/)).toBeInTheDocument();
  await user.selectOptions(within(form).getByLabelText("New owner"), "Synthetic Alice (Member)");
  await user.click(within(form).getByRole("button", { name: "Change owner" }));
  expect(await within(bar).findByText(/1 trip already did/)).toBeInTheDocument();
  expect(lastBody(fetchMock, "POST", "/api/v1/transfers/reassign")).toEqual({
    trips: [10, 11],
    to_user: 2,
  });
});

test("a Member's bulk bar has no Change owner", async () => {
  const user = userEvent.setup();
  renderAt("/trips", [
    MAP,
    { path: "/api/v1/trips", body: { count: 1, items: [makeTrip({ id: 10 })] } },
  ]);
  await screen.findAllByRole("link");
  await user.keyboard("jx");
  const bar = screen.getByRole("region", { name: "Selected trips" });
  expect(within(bar).queryByRole("button", { name: "Change owner…" })).toBeNull();
});
