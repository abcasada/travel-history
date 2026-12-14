import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { PublicPreviewOut, TripSharingOut } from "../api/generated";
import { lastBody, renderAt, requests } from "../test/render";
import { ACCESS, EMPTY_MAP, makeDetail, makeParticipant } from "../test/trips";

const MAP = { path: "/api/v1/trips/map", body: EMPTY_MAP };
const MEDIA = { path: "/api/v1/trips/10/media", body: [] };

function makeSharing(over: Partial<TripSharingOut> = {}): TripSharingOut {
  return {
    mode: "off",
    available: true,
    can_change: true,
    path: null,
    profile_path: null,
    description: "",
    published_at: null,
    pending: false,
    failed: false,
    radius_m: 1000,
    ...over,
  };
}

const PREVIEW: PublicPreviewOut = {
  title: "Synthetic trip",
  description: "Shared words",
  start_date: "2024-05-01",
  end_date: "2024-05-04",
  date_precision: "day",
  mode: null,
  geometry: {
    type: "MultiLineString",
    coordinates: [
      [
        [-97.3, 37.7],
        [-96.2, 37.7],
      ],
    ],
  },
  legs: [{ mode: "drive", first: 0, count: 1 }],
  stops: [{ label: "Synthetic Town, Kansas, United States", date: "2024-05-02" }],
  participants: ["Synthetic Carol"],
  notes: [{ author: null, body: "A public note" }],
  media: [{ media_id: 7, width: 2048, height: 1536 }],
  attribution: [],
  radius_m: 1000,
  legs_total: 2,
  notes_total: 3,
  photos_total: 1,
  stops_total: 1,
};

const people = [
  makeParticipant(1, "Synthetic Carol", { public_consent: true }),
  makeParticipant(2, "Synthetic Bob"),
];

function detail(sharing: TripSharingOut | null, over = {}) {
  return { path: "/api/v1/trips/10", body: makeDetail({ sharing, participants: people, ...over }) };
}

test("the owner turns on an unlisted link and saves it", async () => {
  const shared = makeSharing({ mode: "unlisted", path: "/t/AAAAAAAAAAAAAAAAAAAAAA" });
  const { fetchMock } = renderAt("/trips/10", [
    MAP,
    MEDIA,
    detail(makeSharing()),
    { method: "PUT", path: "/api/v1/trips/10/sharing", body: shared },
  ]);
  const section = await screen.findByRole("region", { name: "Public sharing" });
  expect(within(section).getByText("Not public.")).toBeInTheDocument();
  const save = within(section).getByRole("button", { name: "Save sharing" });
  expect(save).toBeDisabled();
  await userEvent.click(within(section).getByLabelText(/Anyone with the link/));
  await userEvent.type(within(section).getByLabelText("Description on the public page"), "Hi");
  await userEvent.click(save);
  await waitFor(() =>
    expect(lastBody(fetchMock, "PUT", "/api/v1/trips/10/sharing")).toEqual({
      mode: "unlisted",
      description: "Hi",
    }),
  );
});

test("a shared trip shows its link and status, and can get a new link", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const { fetchMock } = renderAt("/trips/10", [
    MAP,
    MEDIA,
    detail(
      makeSharing({
        mode: "listed",
        path: "/t/BBBBBBBBBBBBBBBBBBBBBB",
        published_at: "2026-12-13T10:00:00Z",
      }),
    ),
    { method: "PUT", path: "/api/v1/trips/10/sharing", body: makeSharing() },
    {
      path: "/api/v1/public-profile",
      body: { enabled: false, slug: "", display_name: "", path: null },
    },
  ]);
  const section = await screen.findByRole("region", { name: "Public sharing" });
  expect(
    within(section).getByRole("link", { name: /\/t\/BBBBBBBBBBBBBBBBBBBBBB$/ }),
  ).toBeInTheDocument();
  expect(within(section).getByText(/Public page updated/)).toBeInTheDocument();
  expect(await within(section).findByText(/Your public profile is off/)).toBeInTheDocument();
  await userEvent.click(within(section).getByRole("button", { name: "Make a new link" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "PUT", "/api/v1/trips/10/sharing")).toEqual({ new_link: true }),
  );
});

test("who agreed, and what is left out", async () => {
  renderAt("/trips/10", [MAP, MEDIA, detail(makeSharing())]);
  const list = await screen.findByRole("list", { name: "Public consent" });
  expect(within(list).getByText(/Synthetic Carol/)).toHaveTextContent("agreed");
  expect(within(list).getByText(/Synthetic Bob/)).toHaveTextContent("hasn't agreed");
});

test("the preview shows exactly the builder's content", async () => {
  const { fetchMock } = renderAt("/trips/10", [
    MAP,
    MEDIA,
    detail(makeSharing()),
    { path: "/api/v1/trips/10/sharing/preview", body: PREVIEW },
  ]);
  const section = await screen.findByRole("region", { name: "Public sharing" });
  await userEvent.click(within(section).getByRole("button", { name: "Preview" }));
  const preview = await screen.findByRole("article", { name: "Public page preview" });
  expect(within(preview).getByText("Synthetic trip")).toBeInTheDocument();
  expect(within(preview).getByText(/with Synthetic Carol/)).toBeInTheDocument();
  expect(within(preview).queryByText(/Synthetic Bob/)).not.toBeInTheDocument();
  expect(within(preview).getByText(/1 of 2 legs/)).toBeInTheDocument();
  expect(within(preview).getByText("A public note")).toBeInTheDocument();
  expect(within(preview).getByRole("img", { name: "Public route map" })).toBeInTheDocument();
  expect(within(preview).getByRole("img", { name: "Shown on the public page" })).toHaveAttribute(
    "src",
    "/api/v1/media/7/thumb",
  );
  expect(requests(fetchMock)).toContain("GET /api/v1/trips/10/sharing/preview");
});

test("the Admin sees the sharing but can't change it", async () => {
  renderAt("/trips/10", [
    MAP,
    MEDIA,
    detail(makeSharing({ can_change: false }), { access: { ...ACCESS.owner, share: false } }),
  ]);
  const section = await screen.findByRole("region", { name: "Public sharing" });
  expect(within(section).queryByRole("form", { name: "Sharing settings" })).not.toBeInTheDocument();
  expect(within(section).getByRole("button", { name: "Preview" })).toBeInTheDocument();
});

test("sharing switched off on the server: only 'Not public' can be chosen", async () => {
  renderAt("/trips/10", [MAP, MEDIA, detail(makeSharing({ available: false }))]);
  const section = await screen.findByRole("region", { name: "Public sharing" });
  expect(within(section).getByText(/turned off on this server/)).toBeInTheDocument();
  expect(within(section).getByLabelText(/Anyone with the link/)).toBeDisabled();
  expect(within(section).getByLabelText(/Not public/)).toBeEnabled();
});

test("people who can't read the sharing settings see no section", async () => {
  renderAt("/trips/10", [MAP, MEDIA, detail(null, { access: ACCESS.participant })]);
  await screen.findByRole("region", { name: "Notes" });
  expect(screen.queryByRole("region", { name: "Public sharing" })).not.toBeInTheDocument();
});
