import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type {
  MediaOut,
  PublicPreviewOut,
  PublicProfileOut,
  TripSharingOut,
} from "../api/generated";
import { lastBody, renderAt, requests } from "../test/render";
import { ACCESS, EMPTY_MAP, makeDetail, makeParticipant } from "../test/trips";

const MAP = { path: "/api/v1/trips/map", body: EMPTY_MAP };
const MEDIA = { path: "/api/v1/trips/10/media", body: [] };

function makeSharing(over: Partial<TripSharingOut> = {}): TripSharingOut {
  return {
    mode: "off",
    available: true,
    can_change: true,
    can_withdraw: true,
    path: null,
    profile_path: null,
    description: "",
    show_times: false,
    published_at: null,
    pending: false,
    failed: false,
    radius_m: 1000,
    unprotected_homes: 0,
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
  unprotected_homes: 0,
  legs_total: 2,
  notes_total: 3,
  photos_total: 1,
  stops_total: 1,
};

function makeProfile(over: Partial<PublicProfileOut> = {}): PublicProfileOut {
  return {
    enabled: false,
    slug: "",
    display_name: "",
    bio: "",
    avatar_media_id: null,
    allow_indexing: false,
    indexing_allowed_at: null,
    path: null,
    ...over,
  };
}

function photo(id: number, authorId: number): MediaOut {
  return {
    id,
    trip_id: 10,
    author: { id: authorId, display_name: authorId === 1 ? "Synthetic Member" : "Someone Else" },
    public_consent: false,
    created_at: "2026-12-01T10:00:00Z",
    can_edit: authorId === 1,
    can_delete: authorId === 1,
    leg_id: null,
    stop_id: null,
    source: "local",
    width: 2048,
    height: 1536,
    captured_at: null,
    captured_tz: "",
    caption: "",
    public_selected: false,
  };
}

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
      body: makeProfile(),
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

test("a Viewer who owns a shared trip can only take its page down", async () => {
  const { fetchMock } = renderAt("/trips/10", [
    MAP,
    MEDIA,
    detail(makeSharing({ can_change: false, mode: "unlisted", path: "/t/synthetic" }), {
      access: { ...ACCESS.owner, share: false },
    }),
    { method: "PUT", path: "/api/v1/trips/10/sharing", body: makeSharing({ can_change: false }) },
  ]);
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const section = await screen.findByRole("region", { name: "Public sharing" });
  expect(within(section).queryByRole("form", { name: "Sharing settings" })).not.toBeInTheDocument();
  await userEvent.click(within(section).getByRole("button", { name: "Take the page down" }));
  await waitFor(() => expect(requests(fetchMock)).toContain("PUT /api/v1/trips/10/sharing"));
  expect(lastBody(fetchMock, "PUT", "/api/v1/trips/10/sharing")).toEqual({ mode: "off" });
});

test("homes without a map pin are counted and keep the page down", async () => {
  renderAt("/trips/10", [
    MAP,
    MEDIA,
    detail(makeSharing({ mode: "unlisted", path: "/t/synthetic", unprotected_homes: 2 })),
  ]);
  const section = await screen.findByRole("region", { name: "Public sharing" });
  expect(within(section).getByRole("alert")).toHaveTextContent(
    "2 homes of people on this trip have no map pin",
  );
  expect(within(section).getByText(/down until every home has a map pin/)).toBeInTheDocument();
});

test("turning sharing on says the link is new", async () => {
  renderAt("/trips/10", [MAP, MEDIA, detail(makeSharing())]);
  const section = await screen.findByRole("region", { name: "Public sharing" });
  expect(within(section).queryByText(/gets a new link/)).not.toBeInTheDocument();
  await userEvent.click(within(section).getByLabelText(/Anyone with the link/));
  expect(within(section).getByText(/gets a new link/)).toBeInTheDocument();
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

test("the owner shows times as well as dates", async () => {
  const { fetchMock } = renderAt("/trips/10", [
    MAP,
    MEDIA,
    detail(makeSharing({ mode: "unlisted", path: "/t/CCCCCCCCCCCCCCCCCCCCCC" })),
    {
      method: "PUT",
      path: "/api/v1/trips/10/sharing",
      body: makeSharing({ mode: "unlisted", show_times: true }),
    },
  ]);
  const section = await screen.findByRole("region", { name: "Public sharing" });
  const times = within(section).getByLabelText(/Show times as well as dates/);
  expect(times).not.toBeChecked();
  await userEvent.click(times);
  await userEvent.click(within(section).getByRole("button", { name: "Save sharing" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "PUT", "/api/v1/trips/10/sharing")).toEqual({
      mode: "unlisted",
      description: "",
      show_times: true,
    }),
  );
});

test("the profile takes a bio, one of your own photos and the indexing opt-in", async () => {
  const { fetchMock } = renderAt("/trips/10", [
    MAP,
    { path: "/api/v1/trips/10/media", body: [photo(5, 1), photo(6, 2)] },
    detail(makeSharing({ mode: "listed", path: "/t/DDDDDDDDDDDDDDDDDDDDDD" })),
    {
      path: "/api/v1/public-profile",
      body: makeProfile({ enabled: true, slug: "synthetic-m", display_name: "M", path: "/u/m" }),
    },
    {
      method: "PUT",
      path: "/api/v1/public-profile",
      body: makeProfile({ enabled: true, slug: "synthetic-m", display_name: "M" }),
    },
  ]);
  const profile = await screen.findByRole("group", { name: "Public profile" });
  await userEvent.type(within(profile).getByLabelText("A few words about you"), "Hello");
  const picture = within(profile).getByRole("group", { name: "Profile picture" });
  // Only my own photo is offered, not someone else's on the same trip.
  expect(within(picture).getAllByRole("img")).toHaveLength(1);
  expect(within(picture).getByRole("img")).toHaveAttribute("src", "/api/v1/media/5/thumb");
  await userEvent.click(within(picture).getByLabelText("Use"));
  const indexing = within(profile).getByLabelText(/Let search engines list my profile/);
  expect(indexing).not.toBeChecked();
  await userEvent.click(indexing);
  await userEvent.click(within(profile).getByRole("button", { name: "Save profile" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "PUT", "/api/v1/public-profile")).toEqual({
      enabled: true,
      slug: "synthetic-m",
      display_name: "M",
      bio: "Hello",
      avatar_media_id: 5,
      allow_indexing: true,
    }),
  );
});

test("a current picture from another trip stays offered and can be removed", async () => {
  const { fetchMock } = renderAt("/trips/10", [
    MAP,
    MEDIA,
    detail(makeSharing({ mode: "listed", path: "/t/EEEEEEEEEEEEEEEEEEEEEE" })),
    {
      path: "/api/v1/public-profile",
      body: makeProfile({
        enabled: true,
        slug: "synthetic-m",
        display_name: "M",
        avatar_media_id: 42,
        allow_indexing: true,
        indexing_allowed_at: "2026-12-01T10:00:00Z",
        path: "/u/synthetic-m",
      }),
    },
    { method: "PUT", path: "/api/v1/public-profile", body: makeProfile() },
  ]);
  const profile = await screen.findByRole("group", { name: "Public profile" });
  expect(within(profile).getByRole("img", { name: "Your current picture" })).toHaveAttribute(
    "src",
    "/api/v1/media/42/thumb",
  );
  expect(within(profile).getByLabelText(/Let search engines list my profile/)).toBeChecked();
  await userEvent.click(within(profile).getByLabelText("None"));
  await userEvent.click(within(profile).getByRole("button", { name: "Save profile" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "PUT", "/api/v1/public-profile")).toMatchObject({
      avatar_media_id: null,
      allow_indexing: true,
    }),
  );
});

test("the preview shows stop times only when the builder includes them", async () => {
  renderAt("/trips/10", [
    MAP,
    MEDIA,
    detail(makeSharing()),
    {
      path: "/api/v1/trips/10/sharing/preview",
      body: {
        ...PREVIEW,
        stops: [{ label: "Synthetic Town", date: "2024-05-02", arrive_time: "21:30" }],
      },
    },
  ]);
  const section = await screen.findByRole("region", { name: "Public sharing" });
  await userEvent.click(within(section).getByRole("button", { name: "Preview" }));
  const stops = await screen.findByRole("list", { name: "Public stops" });
  expect(stops).toHaveTextContent("Synthetic Town 2024-05-02 21:30");
});
