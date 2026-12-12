/** Duplicate trips in the UI (item 34, D-320): the trip page's offer, "not the same trip", the
 * merge page's preview (which trip stays, what moves, what stays behind, who sees it) and the
 * confirm that sends back what was seen. All data is synthetic. */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type {
  MeOut,
  MergePreviewOut,
  TripAccessOut,
  TripDuplicateOut,
  TripOut,
} from "../api/generated";
import { ME } from "../test/fetch";
import { lastBody, renderAt, requests } from "../test/render";
import { ACCESS, EMPTY_MAP, makeDetail, makeTrip } from "../test/trips";
import { defaultSurvivor, whyLine } from "./duplicates";

const OWNER = { id: 2, display_name: "Synthetic Owner" };
const MEMBER = { id: 1, display_name: "Synthetic Member" };

function dupTrip(trip: TripOut) {
  return {
    id: trip.id,
    title: trip.title,
    start_date: trip.start_date,
    end_date: trip.end_date,
    visibility: trip.visibility,
    owner: trip.owner,
    is_owner: trip.is_owner,
    created_at: trip.created_at,
  };
}

// Mine (10, made later) and my earlier copy of the same weekend (20).
const MINE = makeTrip({
  id: 10,
  title: "Synthetic lake weekend",
  created_at: "2024-05-04T10:00:00Z",
});
const EARLIER = makeTrip({
  id: 20,
  title: "Synthetic lake trip",
  created_at: "2024-05-02T10:00:00Z",
});
// Someone else's trip of the same weekend that I'm on.
const THEIRS = makeTrip({
  id: 30,
  title: "Synthetic family lake trip",
  owner: OWNER,
  is_owner: false,
  access: ACCESS.participant,
  created_at: "2024-05-01T10:00:00Z",
});

function offer(over: Partial<TripDuplicateOut> = {}): TripDuplicateOut {
  return {
    trip: dupTrip(MINE),
    other: dupTrip(EARLIER),
    overlap_days: 3,
    reason: "people",
    shared_people: [{ id: 7, display_name: "Synthetic Member" }],
    action: "merge",
    earlier: true,
    ...over,
  };
}

function ref(trip: TripOut) {
  const { is_owner: _mine, ...rest } = dupTrip(trip);
  return rest;
}

function preview(over: Partial<MergePreviewOut> = {}): MergePreviewOut {
  return {
    kind: "merge",
    allowed: true,
    refusal: null,
    can_swap: true,
    survivor: ref(EARLIER),
    other: ref(MINE),
    result: {
      title: EARLIER.title,
      start_date: "2024-05-01",
      end_date: "2024-05-03",
      visibility: "participants",
    },
    legs: [
      {
        id: 300,
        mode: "drive",
        label: "Synthetic Home → Synthetic Lake",
        start_utc: "2024-05-01T14:00:00Z",
        author: MEMBER,
        becomes: "core",
        route_versions: 2,
      },
    ],
    duplicate_legs: [[200, 300]],
    stops_moved: 1,
    stops_left_behind: [],
    notes: 2,
    trip_notes: "appended",
    photos: 3,
    tracks: 0,
    tags: [{ name: "lakes", author: MEMBER }],
    tags_already_there: 1,
    people_added: [{ id: 8, display_name: "Synthetic Cousin" }],
    people_not_carried: [],
    leg_people_dropped: [],
    review_flags: 1,
    review_flags_fate: "moved",
    sheet_links: 0,
    sheet_links_fate: "moved",
    frozen_authors: [],
    audience: {
      survivor_gains: [{ id: 8, display_name: "Synthetic Cousin" }],
      survivor_loses: [],
      other_gains: [],
      other_loses: [],
    },
    seen: "seen-1",
    ...over,
  };
}

const MOVED = {
  legs: 1,
  stops: 1,
  notes: 2,
  photos: 3,
  tracks: 0,
  tags: 1,
  participants: 1,
  review_flags: 1,
  photo_uploads: 0,
};

function tripPage(access: TripAccessOut, offers: TripDuplicateOut[], me: MeOut = ME as MeOut) {
  return renderAt(
    "/trips/10",
    [
      { path: "/api/v1/trips/map", body: EMPTY_MAP },
      { path: "/api/v1/trips/10", body: makeDetail({ access }) },
      { path: "/api/v1/trips/10/tags", body: [] },
      { path: "/api/v1/tags", body: [] },
      { path: "/api/v1/trips/10/media", body: [] },
      { path: "/api/v1/trips/10/notes", body: [] },
      { path: "/api/v1/trips/10/duplicates", body: offers },
      { method: "POST", path: "/api/v1/trips/10/duplicates/20/dismiss", status: 204 },
    ],
    me,
  );
}

describe("the trip page's offer", () => {
  it("offers to merge a look-alike of one's own, and forgets it when it isn't the same", async () => {
    const { fetchMock } = tripPage(ACCESS.owner, [offer()]);
    const row = await screen.findByRole("listitem", { name: "Looks like Synthetic lake trip" });
    expect(within(row).getByText("Both have Synthetic Member · 3 days overlap")).toBeTruthy();
    expect(within(row).getByRole("link", { name: "Merge…" }).getAttribute("href")).toBe(
      "/trips/10/merge?with=20",
    );
    fireEvent.click(within(row).getByRole("button", { name: /Not the same trip/ }));
    await waitFor(() =>
      expect(requests(fetchMock)).toContain("POST /api/v1/trips/10/duplicates/20/dismiss"),
    );
    // The page's own action, for any other trip.
    const links = screen
      .getAllByRole("link", { name: "Merge…" })
      .map((a) => a.getAttribute("href"));
    expect(links).toContain("/trips/10/merge");
  });

  it("offers a participant to add their own trip to someone else's", async () => {
    tripPage(ACCESS.owner, [offer({ other: dupTrip(THEIRS), action: "join", earlier: true })]);
    const link = await screen.findByRole("link", {
      name: "Add this trip to Synthetic Owner's trip…",
    });
    expect(link.getAttribute("href")).toBe("/trips/10/merge?with=30");
  });

  it("says who can act when only the other owner can", async () => {
    tripPage(ACCESS.owner, [offer({ other: dupTrip(THEIRS), action: null })]);
    expect(
      await screen.findByText("Synthetic Owner can add their trip to this one from their trip."),
    ).toBeTruthy();
  });

  it("asks nothing for people who couldn't act on it", async () => {
    const { fetchMock } = tripPage(ACCESS.other, [offer()]);
    await screen.findByRole("heading", { name: "Synthetic lake weekend" });
    expect(requests(fetchMock)).not.toContain("GET /api/v1/trips/10/duplicates");
    expect(screen.queryByRole("link", { name: "Merge…" })).toBeNull();
  });
});

function mergePage(url: string, body: (url: string) => MergePreviewOut, extra = []) {
  return renderAt(url, [
    { path: "/api/v1/trips/map", body: EMPTY_MAP },
    { path: "/api/v1/trips/10", body: makeDetail({ ...MINE }) },
    { path: "/api/v1/trips/20", body: makeDetail({ ...EARLIER }) },
    { path: "/api/v1/trips/30", body: makeDetail({ ...THEIRS }) },
    { path: "/api/v1/trips/10/duplicates", body: [offer()] },
    { path: "/api/v1/trips/merge/preview", body },
    ...extra,
  ]);
}

describe("the merge page", () => {
  it("keeps the trip made first, shows what moves and merges what was seen", async () => {
    const { fetchMock } = mergePage("/trips/10/merge?with=20", () => preview(), [
      {
        method: "POST",
        path: "/api/v1/trips/merge",
        body: { kind: "merge", survivor_id: 20, other_id: 10, moved: MOVED },
      },
    ] as never);
    const section = await screen.findByRole("region", { name: "What will happen" });
    expect(requests(fetchMock)).toContain(
      "GET /api/v1/trips/merge/preview?survivor_id=20&other_id=10",
    );
    for (const text of [
      /1 leg with their saved routes/,
      /2 notes, 3 photos, 0 GPS tracks; its notes are added/,
      "Added to who went: Synthetic Cousin",
      /1 review flag move with it/,
      /Will see “Synthetic lake trip” for the first time: Synthetic Cousin/,
      /One leg looks like a leg the trip has already/,
    ]) {
      expect(within(section).getByText(text)).toBeTruthy();
    }
    fireEvent.click(within(section).getByRole("button", { name: "Merge" }));
    await waitFor(() => expect(screen.getByTestId("location").textContent).toBe("/trips/20"));
    expect(lastBody(fetchMock, "POST", "/api/v1/trips/merge")).toEqual({
      survivor_id: 20,
      other_id: 10,
      seen: "seen-1",
    });
    // The merged-away trip is gone: nothing asks for it again.
    const sent = requests(fetchMock);
    const after = sent.slice(sent.indexOf("POST /api/v1/trips/merge") + 1);
    expect(after.filter((r) => r.startsWith("GET /api/v1/trips/10"))).toEqual([]);
  });

  it("can keep the other trip instead", async () => {
    const { fetchMock } = mergePage("/trips/10/merge?with=20", (url) =>
      new URL(url).searchParams.get("survivor_id") === "10"
        ? preview({ survivor: ref(MINE), other: ref(EARLIER), seen: "seen-2" })
        : preview(),
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "Keep “Synthetic lake weekend” instead" }),
    );
    await waitFor(() =>
      expect(requests(fetchMock)).toContain(
        "GET /api/v1/trips/merge/preview?survivor_id=10&other_id=20",
      ),
    );
    expect(screen.getByTestId("location").textContent).toBe("/trips/10/merge?with=20&keep=other");
  });

  it("adds one's own trip to someone else's, saying what stays behind", async () => {
    const join = preview({
      kind: "join",
      can_swap: false,
      survivor: ref(THEIRS),
      other: ref(MINE),
      stops_moved: 0,
      stops_left_behind: [{ id: 400, name: "Synthetic Pier" }],
      people_not_carried: [{ id: 9, display_name: "Synthetic Kid" }],
      trip_notes: "note",
      legs: [{ ...preview().legs[0], becomes: "contribution" } as MergePreviewOut["legs"][0]],
    });
    const { fetchMock } = mergePage("/trips/10/merge?with=30", () => join, [
      {
        method: "POST",
        path: "/api/v1/trips/30/join",
        body: { kind: "join", survivor_id: 30, other_id: 10, moved: MOVED },
      },
    ] as never);
    const section = await screen.findByRole("region", { name: "What will happen" });
    expect(requests(fetchMock)).toContain(
      "GET /api/v1/trips/merge/preview?survivor_id=30&other_id=10",
    );
    expect(
      within(section).getByText(/Synthetic Pier\. Your legs keep the place names/),
    ).toBeTruthy();
    expect(within(section).getByText(/so not added: Synthetic Kid/)).toBeTruthy();
    expect(within(section).queryByRole("button", { name: /instead/ })).toBeNull();
    fireEvent.click(within(section).getByRole("button", { name: "Add my trip" }));
    await waitFor(() => expect(screen.getByTestId("location").textContent).toBe("/trips/30"));
    expect(lastBody(fetchMock, "POST", "/api/v1/trips/30/join")).toEqual({
      from_trip_id: 10,
      seen: "seen-1",
    });
  });

  it("shows why not, and offers no button, when it isn't allowed", async () => {
    mergePage("/trips/10/merge?with=30", () =>
      preview({
        kind: "join",
        allowed: false,
        refusal: "You're not on Synthetic Owner's trip. Ask Synthetic Owner to add you first.",
        survivor: ref(THEIRS),
        other: ref(MINE),
      }),
    );
    expect(await screen.findByRole("alert")).toHaveProperty(
      "textContent",
      "You're not on Synthetic Owner's trip. Ask Synthetic Owner to add you first.",
    );
    expect(screen.queryByRole("button", { name: "Add my trip" })).toBeNull();
  });

  it("asks to look again when the trips changed since the preview", async () => {
    mergePage("/trips/10/merge?with=20", () => preview(), [
      {
        method: "POST",
        path: "/api/v1/trips/merge",
        status: 409,
        body: { detail: "the trips changed since the preview; look again" },
      },
    ] as never);
    fireEvent.click(await screen.findByRole("button", { name: "Merge" }));
    expect(
      await screen.findByText(
        "The trips changed since this preview. Look again before confirming.",
      ),
    ).toBeTruthy();
  });

  it("picks the other trip from the offers", async () => {
    mergePage("/trips/10/merge", () => preview());
    const offers = await screen.findByRole("region", { name: "Looks like the same trip" });
    fireEvent.click(within(offers).getByRole("button", { name: "Pick" }));
    await waitFor(() =>
      expect(screen.getByTestId("location").textContent).toBe("/trips/10/merge?with=20"),
    );
  });
});

describe("helpers", () => {
  it("keeps the earlier of one owner's trips and the other owner's trip in a join", () => {
    expect(defaultSurvivor(MINE, EARLIER).map((t) => t.id)).toEqual([20, 10]);
    expect(defaultSurvivor(EARLIER, MINE).map((t) => t.id)).toEqual([20, 10]);
    expect(defaultSurvivor(MINE, THEIRS).map((t) => t.id)).toEqual([30, 10]);
  });

  it("words why two trips look alike", () => {
    expect(
      whyLine(
        offer({
          shared_people: [
            { id: 1, display_name: "A" },
            { id: 2, display_name: "B" },
            { id: 3, display_name: "C" },
          ],
          overlap_days: 1,
        }),
      ),
    ).toBe("Both have A, B and C · 1 day overlap");
    expect(whyLine(offer({ reason: "owner", shared_people: [] }))).toBe(
      "Nobody is listed on one of them · 3 days overlap",
    );
  });
});
