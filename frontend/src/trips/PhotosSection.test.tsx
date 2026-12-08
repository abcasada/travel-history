import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { MediaOut, PhotoUploadOut } from "../api/generated";
import { hasUnsavedInput } from "../auth/unsaved";
import { lastBody, renderAt, requests } from "../test/render";
import { ACCESS, EMPTY_MAP, makeDetail } from "../test/trips";
import { photoPolling } from "../upload/chunkedUpload";
import { takenLabel } from "./PhotosSection";

const MAP = { path: "/api/v1/trips/map", body: EMPTY_MAP };

function makePhoto(over: Partial<MediaOut> = {}): MediaOut {
  return {
    id: 5,
    trip_id: 10,
    author: { id: 1, display_name: "Synthetic Member" },
    public_consent: false,
    created_at: "2026-12-01T10:00:00Z",
    can_edit: true,
    can_delete: true,
    leg_id: null,
    stop_id: null,
    source: "local",
    width: 2048,
    height: 1536,
    captured_at: "2024-05-01T12:30:00Z",
    captured_tz: "+02:00",
    caption: "",
    public_selected: false,
    ...over,
  };
}

const SESSION: PhotoUploadOut = {
  id: "p1",
  trip_id: 10,
  total_size: 10,
  chunk_size: 1024,
  received_bytes: 0,
  next_index: 0,
  status: "open",
  error: "",
  media_id: null,
  created_at: "2026-12-01T10:00:00Z",
};

const trip = (over = {}) => ({ path: "/api/v1/trips/10", body: makeDetail(over) });
const media = (rows: MediaOut[]) => ({ path: "/api/v1/trips/10/media", body: rows });

function photoFile() {
  return new File([new Uint8Array(10)], "synthetic.jpg", { type: "image/jpeg" });
}

// The upload's status poll runs at once instead of after 1 s, which raced findBy's window.
beforeEach(() => {
  photoPolling.ms = 0;
});
afterEach(() => {
  photoPolling.ms = 1000;
  vi.restoreAllMocks();
});

test("thumbnails come from the permission-checked endpoint; the cover is marked", async () => {
  renderAt("/trips/10", [
    MAP,
    trip({ cover_media_id: 6 }),
    media([makePhoto(), makePhoto({ id: 6, author: { id: 2, display_name: "Synthetic Kid" } })]),
  ]);
  const grid = await screen.findByRole("list", { name: "Trip photos" });
  const images = within(grid).getAllByRole("img");
  expect(images.map((img) => img.getAttribute("src"))).toEqual([
    "/api/v1/media/5/thumb",
    "/api/v1/media/6/thumb",
  ]);
  expect(within(grid).getAllByText("Cover")).toHaveLength(1);
  expect(images[1]?.closest("li")).toHaveTextContent("Cover");
  expect(screen.getByText(/49 left for you/)).toBeInTheDocument();
});

test("the owner makes a participant's photo the cover", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt("/trips/10", [
    MAP,
    trip(),
    media([
      makePhoto({ id: 6, author: { id: 2, display_name: "Synthetic Kid" }, can_delete: false }),
    ]),
    { method: "PUT", path: "/api/v1/trips/10/cover", body: { cover_media_id: 6 } },
  ]);
  await user.click(await screen.findByRole("button", { name: "Open photo by Synthetic Kid" }));
  const viewer = screen.getByRole("dialog", { name: "Photo" });
  expect(within(viewer).getByRole("img")).toHaveAttribute("src", "/api/v1/media/6/display");
  expect(within(viewer).queryByRole("button", { name: "Delete" })).not.toBeInTheDocument();
  await user.click(within(viewer).getByRole("button", { name: "Make cover" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "PUT", "/api/v1/trips/10/cover")).toEqual({ media_id: 6 }),
  );
});

test("a participant sees no cover controls but deletes their own photo", async () => {
  const user = userEvent.setup();
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const { fetchMock } = renderAt("/trips/10", [
    MAP,
    trip({
      is_owner: false,
      access: ACCESS.participant,
    }),
    media([makePhoto()]),
    { method: "DELETE", path: "/api/v1/media/5", status: 204 },
  ]);
  await user.click(await screen.findByRole("button", { name: "Open photo by Synthetic Member" }));
  const viewer = screen.getByRole("dialog", { name: "Photo" });
  expect(within(viewer).queryByRole("button", { name: "Make cover" })).not.toBeInTheDocument();
  await user.click(within(viewer).getByRole("button", { name: "Delete" }));
  await waitFor(() => expect(requests(fetchMock)).toContain("DELETE /api/v1/media/5"));
});

test("a reader without contribution rights gets no add button", async () => {
  renderAt("/trips/10", [
    MAP,
    trip({
      is_owner: false,
      access: ACCESS.other,
    }),
    media([]),
  ]);
  expect(await screen.findByText("No photos yet.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Add photos" })).not.toBeInTheDocument();
});

test("offline, adding photos is refused clearly", async () => {
  vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
  renderAt("/trips/10", [MAP, trip(), media([])]);
  expect(await screen.findByRole("button", { name: "Add photos" })).toBeDisabled();
  expect(screen.getByText(/Photos can be added once you're back online/)).toBeInTheDocument();
});

test("at the limit the add button is disabled", async () => {
  renderAt("/trips/10", [MAP, trip({ photo_limit_per_contributor: 1 }), media([makePhoto()])]);
  const add = await screen.findByRole("button", { name: "Add photos" });
  await waitFor(() => expect(add).toBeDisabled());
  expect(screen.getByText(/0 left for you/)).toBeInTheDocument();
});

test("an upload holds the page as unsaved and shows the server's refusal", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt("/trips/10", [
    MAP,
    trip(),
    media([]),
    { method: "POST", path: "/api/v1/trips/10/photos/uploads", status: 201, body: SESSION },
    {
      method: "PUT",
      path: "/api/v1/photos/uploads/p1/chunks/0",
      body: { ...SESSION, received_bytes: 10, next_index: 1 },
    },
    {
      method: "POST",
      path: "/api/v1/photos/uploads/p1/complete",
      status: 202,
      body: { ...SESSION, received_bytes: 10, status: "processing" },
    },
    {
      path: "/api/v1/photos/uploads/p1",
      body: { ...SESSION, status: "failed", error: "this file isn't a photo this app can read" },
    },
  ]);
  // The status poll's answer waits until the test has seen the "processing" state.
  let answerPoll = () => {};
  const polled = new Promise<void>((resolve) => {
    answerPoll = resolve;
  });
  const base = fetchMock.getMockImplementation();
  fetchMock.mockImplementation(async (input, init) => {
    const url = new URL(String(input), "http://localhost");
    const get = (init?.method ?? "GET").toUpperCase() === "GET";
    if (get && url.pathname === "/api/v1/photos/uploads/p1") await polled;
    return (base as NonNullable<typeof base>)(input, init);
  });
  await screen.findByRole("button", { name: "Add photos" });
  await user.upload(screen.getByTestId("photo-input"), photoFile());
  expect(await screen.findByText("processing…")).toBeInTheDocument();
  expect(hasUnsavedInput()).toBe(true);
  answerPoll();
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "This file isn't a photo this app can read",
  );
  await waitFor(() => expect(hasUnsavedInput()).toBe(false));
  expect(requests(fetchMock)).toContain("PUT /api/v1/photos/uploads/p1/chunks/0");
  await user.click(screen.getByRole("button", { name: "Dismiss" }));
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

test("a refused start (the limit) is shown in the server's words", async () => {
  const user = userEvent.setup();
  renderAt("/trips/10", [
    MAP,
    trip(),
    media([]),
    {
      method: "POST",
      path: "/api/v1/trips/10/photos/uploads",
      status: 413,
      body: { detail: "photos can be at most 40 MB" },
    },
  ]);
  await screen.findByRole("button", { name: "Add photos" });
  await user.upload(screen.getByTestId("photo-input"), photoFile());
  expect(await screen.findByRole("alert")).toHaveTextContent("Photos can be at most 40 MB");
});

test("capture time is shown in the zone or offset it was taken in", () => {
  expect(takenLabel(makePhoto({ captured_at: null }))).toBe("");
  expect(takenLabel(makePhoto())).toMatch(/2:30\sPM UTC\+02:00$|14:30 UTC\+02:00$/);
  expect(takenLabel(makePhoto({ captured_tz: "Europe/Paris" }))).toMatch(/2:30|14:30/);
});

test("only a photo's author decides whether it may appear on a public page; the cover is set_cover", async () => {
  const user = userEvent.setup();
  const mine = makePhoto();
  const theirs = makePhoto({
    id: 6,
    author: { id: 2, display_name: "Synthetic Owner" },
    can_edit: false,
    can_delete: false,
  });
  const { fetchMock } = renderAt("/trips/10", [
    MAP,
    trip({ access: ACCESS.participant }),
    media([mine, theirs]),
    { method: "PATCH", path: "/api/v1/media/5", body: { ...mine, public_consent: true } },
  ]);
  await user.click(await screen.findByRole("button", { name: "Open photo by Synthetic Owner" }));
  let viewer = screen.getByRole("dialog", { name: "Photo" });
  expect(within(viewer).queryByLabelText("May appear on a public page")).toBeNull();
  expect(within(viewer).queryByRole("button", { name: "Make cover" })).toBeNull();
  await user.click(within(viewer).getByRole("button", { name: "Close photo" }));
  await user.click(screen.getByRole("button", { name: "Open photo by Synthetic Member" }));
  viewer = screen.getByRole("dialog", { name: "Photo" });
  expect(within(viewer).queryByRole("button", { name: "Make cover" })).toBeNull();
  await user.click(within(viewer).getByLabelText("May appear on a public page"));
  await waitFor(() =>
    expect(lastBody(fetchMock, "PATCH", "/api/v1/media/5")).toEqual({ public_consent: true }),
  );
});
