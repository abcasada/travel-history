/** The review queue (item 19): the list, evidence, every key and button, merge and split at the
 * edges, review flags, "Detect again" and the map preview. Synthetic data only. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type {
  CandidateOut,
  FlagOut,
  MeOut,
  ReviewLegOut,
  SheetFlagReviewOut,
  TripDuplicateOut,
  TripMapOut,
} from "../api/generated";
import { ME } from "../test/fetch";
import { setDesktopMedia } from "../test/media";
import { lastBody, renderAt, requests } from "../test/render";
import { EMPTY_MAP } from "../test/trips";

const MEMBER = { ...ME, person_id: 3 } as MeOut;

const SHEET_REVIEW: SheetFlagReviewOut = {
  flag_id: 8,
  trip_id: 40,
  trip_title: "Synthetic sheet trip",
  state: "current",
  message: "",
  newer_flag_id: null,
  tab: "Loop",
  original_name: "trips.xlsx",
  imported_at: "2026-12-01T10:00:00Z",
  trip_updated_at: "2026-12-01T09:00:00Z",
  trip_changed: false,
  diff: {
    trip: [{ field: "title", old: "Old", new: "New" }],
    people_added: [],
    tags_added: [],
    stops: { added: [], changed: [], kept: [] },
    legs: { added: [], changed: [], kept: [] },
  },
  leg_needs: {},
  unknown_people: [],
};

function leg(id: number, sequence: number, origin: string, destination: string): ReviewLegOut {
  return {
    id,
    sequence,
    mode: "drive",
    start_utc: "2019-06-05T14:00:00Z",
    end_utc: "2019-06-05T18:00:00Z",
    start_tz: "America/Chicago",
    end_tz: "America/Chicago",
    time_precision: "exact",
    origin,
    destination,
    distance_m: 430_000,
    route_kind: "gps",
    flight_number: "",
    airline_name: null,
    record_id: null,
    timeline_segments: 1,
  };
}

function candidate(over: Partial<CandidateOut>): CandidateOut {
  return {
    id: 1,
    title: "Synthetic trip",
    status: "candidate",
    source: "detected",
    start_date: "2019-06-05",
    end_date: "2019-06-07",
    date_precision: "day",
    created_at: "2026-12-06T00:00:00Z",
    needs_review: false,
    detection: {
      kind: "overnight",
      start_utc: "2019-06-05T14:00:00Z",
      end_utc: "2019-06-07T18:00:00Z",
      evidence: {
        nights_away: 2,
        nights_inferred: 1,
        nights_unknown: 0,
        max_distance_km: 430,
        hours: 52,
        start: "home",
        end: "home",
        home_changed: false,
        legs_from_timeline: 2,
        legs_from_points: 0,
      },
    },
    legs: [leg(11, 1, "Hays", "Kansas City"), leg(12, 2, "Kansas City", "Hays")],
    stops: [
      {
        id: 21,
        kind: "lodging",
        name: "Kansas City",
        arrive_utc: null,
        depart_utc: null,
        tz: "America/Chicago",
        leg_id: null,
      },
    ],
    previous_id: null,
    next_id: null,
    suggested_for: [],
    ...over,
  };
}

const FIRST = candidate({ id: 1, title: "Synthetic trip one", next_id: 2 });
const SECOND = candidate({
  id: 2,
  title: "Synthetic trip two",
  start_date: "2019-06-10",
  end_date: "2019-06-11",
  previous_id: 1,
  next_id: 3,
  legs: [
    leg(31, 1, "Hays", "Salina"),
    leg(32, 2, "Salina", "Denver"),
    leg(33, 3, "Denver", "Hays"),
  ],
});
const THIRD = candidate({
  id: 3,
  title: "Synthetic trip three",
  source: "flight_import",
  detection: null,
  start_date: "2019-07-01",
  end_date: "2019-07-01",
  previous_id: 2,
  legs: [{ ...leg(41, 1, "MCI", "DEN"), mode: "flight", flight_number: "SY 12" }],
  stops: [],
});
const QUEUE = [FIRST, SECOND, THIRD];

const HOME = { id: 9, lon: -99.3, lat: 38.9, status: "confirmed" };

const DEFAULTS = {
  home_radius_m: 805,
  day_trip_min_km: 80.5,
  day_trip_min_hours: 3,
  night_start: "01:00",
  night_end: "05:00",
  stay_radius_m: 200,
  stay_min_minutes: 20,
  min_mode_minutes: 3,
};
const SETTINGS = {
  values: DEFAULTS,
  defaults: DEFAULTS,
  bounds: {
    home_radius_m: { min: 100, max: 10000 },
    day_trip_min_km: { min: 10, max: 2000 },
    day_trip_min_hours: { min: 0.5, max: 24 },
    stay_radius_m: { min: 25, max: 2000 },
    stay_min_minutes: { min: 5, max: 240 },
    min_mode_minutes: { min: 0.5, max: 60 },
  },
  customized: false,
  queued: false,
};

function routes(
  over: {
    list?: CandidateOut[];
    flags?: FlagOut[];
    homes?: unknown[];
    duplicates?: TripDuplicateOut[];
  } = {},
) {
  return [
    { path: "/api/v1/review/candidates", body: over.list ?? QUEUE },
    { path: "/api/v1/review/flags", body: over.flags ?? [] },
    { path: "/api/v1/home-periods", body: over.homes ?? [HOME] },
    {
      path: "/api/v1/purposes",
      body: [
        { id: 2, name: "Vacation", default_visibility: "participants", sort: 1, archived: false },
      ],
    },
    { path: "/api/v1/tags", body: [{ id: 5, name: "lakes", color: "", trip_count: 1 }] },
    { path: "/api/v1/trips/map", body: EMPTY_MAP },
    { path: "/api/v1/review/settings", body: SETTINGS },
    { path: "/api/v1/trips/duplicates", body: over.duplicates ?? [] },
  ];
}

const current = () => screen.findByRole("listitem", { current: true });

test("lists the suggestions, the one under the cursor with its evidence in plain words", async () => {
  renderAt("/review", routes(), MEMBER);
  const card = await current();
  expect(card).toHaveAccessibleName("Suggestion Synthetic trip one");
  const why = within(card).getByRole("list", { name: "Why it's suggested" });
  expect(why).toHaveTextContent(
    "2 nights away from home (1 with no location that night, counted from where you were before and after).",
  );
  expect(why).toHaveTextContent("Up to 267 mi from home.");
  expect(why).toHaveTextContent(/Left home Jun 5, 2019/);
  expect(why).toHaveTextContent("2 legs from Google Timeline.");
  expect(within(card).getByRole("list", { name: "Legs" })).toHaveTextContent(
    /Drive · Hays → Kansas City · Jun 5, 2019.* · 267 mi/,
  );
  expect(within(card).getByText("Stops: Kansas City")).toBeInTheDocument();
  expect(within(card).getAllByRole("button", { name: /^Split after leg/ })).toHaveLength(1);
  expect(screen.getByText("Suggested trips (3)")).toBeInTheDocument();
  expect(
    screen.getByRole("listitem", { name: "Suggestion Synthetic trip two" }),
  ).toBeInTheDocument();
  expect(screen.getByTestId("review-keys")).toHaveTextContent("a accept");
  expect(screen.queryByTestId("no-home")).not.toBeInTheDocument();
});

test("j and k move the cursor through the URL; a click picks a suggestion", async () => {
  const user = userEvent.setup();
  renderAt("/review", routes(), MEMBER);
  await current();
  await user.keyboard("j");
  expect(screen.getByTestId("location")).toHaveTextContent("/review?id=2");
  expect(await current()).toHaveAccessibleName("Suggestion Synthetic trip two");
  await user.keyboard("jj");
  expect(screen.getByTestId("location")).toHaveTextContent("/review?id=3");
  expect(await current()).toHaveTextContent(
    "Grouped from 1 imported flight close together in time.",
  );
  await user.keyboard("k");
  expect(screen.getByTestId("location")).toHaveTextContent("/review?id=2");
  await user.click(
    within(screen.getByRole("listitem", { name: "Suggestion Synthetic trip one" })).getByRole(
      "button",
    ),
  );
  expect(screen.getByTestId("location")).toHaveTextContent("/review?id=1");
});

test("a accepts (confirm and lock), moves on, then t and 1 tag and set the purpose of what was accepted", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt(
    "/review",
    [
      ...routes(),
      {
        method: "POST",
        path: "/api/v1/review/candidates/1/confirm",
        body: { ...FIRST, status: "confirmed" },
      },
      { method: "POST", path: "/api/v1/trips/bulk", body: { updated: 1 } },
    ],
    MEMBER,
  );
  await current();
  await user.keyboard("t");
  expect(await screen.findByText(/Accept a suggestion first/)).toBeInTheDocument();
  await user.keyboard("a");
  await waitFor(() =>
    expect(requests(fetchMock)).toContain("POST /api/v1/review/candidates/1/confirm"),
  );
  expect(
    await screen.findByText("Accepted “Synthetic trip one”: confirmed and locked."),
  ).toBeInTheDocument();
  await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/review?id=2"));
  const accepted = screen.getByRole("region", { name: "Accepted here" });
  expect(within(accepted).getByRole("link", { name: "Synthetic trip one" })).toHaveAttribute(
    "href",
    "/trips/1",
  );
  await user.keyboard("1");
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/trips/bulk")).toEqual({
      trip_ids: [1],
      purpose_id: 2,
    }),
  );
  await user.keyboard("t");
  expect(await within(accepted).findByLabelText("Your tag")).toBeInTheDocument();
  await user.keyboard("{Escape}");
  await waitFor(() =>
    expect(within(accepted).queryByLabelText("Your tag")).not.toBeInTheDocument(),
  );
});

test("r asks first: Esc cancels, r again rejects", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt(
    "/review?id=2",
    [...routes(), { method: "POST", path: "/api/v1/review/candidates/2/reject", status: 204 }],
    MEMBER,
  );
  await current();
  await user.keyboard("r");
  expect(screen.getByRole("group", { name: "Confirm reject" })).toHaveTextContent(
    "Reject “Synthetic trip two”?",
  );
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("group", { name: "Confirm reject" })).not.toBeInTheDocument();
  expect(requests(fetchMock)).not.toContain("POST /api/v1/review/candidates/2/reject");
  await user.keyboard("rr");
  await waitFor(() =>
    expect(requests(fetchMock)).toContain("POST /api/v1/review/candidates/2/reject"),
  );
  expect(await screen.findByText(/Rejected “Synthetic trip two”/)).toBeInTheDocument();
  await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/review?id=3"));
});

test("the buttons do the same: Reject then confirm, Accept", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt(
    "/review?id=3",
    [
      ...routes(),
      { method: "POST", path: "/api/v1/review/candidates/3/reject", status: 204 },
      { method: "POST", path: "/api/v1/review/candidates/3/confirm", body: THIRD },
    ],
    MEMBER,
  );
  const card = await current();
  await user.click(within(card).getByRole("button", { name: "Reject" }));
  await user.click(
    within(screen.getByRole("group", { name: "Confirm reject" })).getByRole("button", {
      name: "Reject",
    }),
  );
  await waitFor(() =>
    expect(requests(fetchMock)).toContain("POST /api/v1/review/candidates/3/reject"),
  );
  // The last one rejected: the cursor goes back to the one before it.
  await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/review?id=2"));
  await user.click(within(await current()).getByRole("button", { name: "Accept" }));
  await waitFor(() =>
    expect(requests(fetchMock)).toContain("POST /api/v1/review/candidates/2/confirm"),
  );
});

test("m and Shift+M merge with the next and previous suggestion, earlier one first", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt(
    "/review?id=2",
    [
      ...routes(),
      {
        method: "POST",
        path: "/api/v1/review/merge",
        body: { ...FIRST, source: "merged", title: "Synthetic trip one" },
      },
    ],
    MEMBER,
  );
  await current();
  await user.keyboard("m");
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/review/merge")).toEqual({ ids: [2, 3] }),
  );
  expect(await screen.findByText("Merged into “Synthetic trip one”.")).toBeInTheDocument();
  await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/review?id=1"));
  await user.keyboard("j");
  await user.keyboard("M");
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/review/merge")).toEqual({ ids: [1, 2] }),
  );
});

test("merging past either end is refused without a request, and the buttons are disabled", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt("/review", routes(), MEMBER);
  const first = await current();
  expect(within(first).getByRole("button", { name: "Merge with previous" })).toBeDisabled();
  expect(within(first).getByRole("button", { name: "Merge with next" })).toBeEnabled();
  await user.keyboard("M");
  expect(await screen.findByText(/This is your first suggestion/)).toBeInTheDocument();
  await user.keyboard("jj");
  const last = await current();
  expect(within(last).getByRole("button", { name: "Merge with next" })).toBeDisabled();
  await user.keyboard("m");
  expect(await screen.findByText(/This is your last suggestion/)).toBeInTheDocument();
  expect(requests(fetchMock).some((r) => r.startsWith("POST"))).toBe(false);
});

test("s chooses a split point, j moves it, Enter splits after that leg", async () => {
  const user = userEvent.setup();
  const parts = [
    { ...SECOND, legs: SECOND.legs.slice(0, 2) },
    { ...SECOND, id: 4, title: "Synthetic trip two (2)", legs: SECOND.legs.slice(2) },
  ];
  const { fetchMock } = renderAt(
    "/review?id=2",
    [...routes(), { method: "POST", path: "/api/v1/review/candidates/2/split", body: parts }],
    MEMBER,
  );
  const card = await current();
  expect(within(card).getAllByRole("button", { name: /^Split after leg/ })).toHaveLength(2);
  await user.keyboard("s");
  expect(within(card).getByText(/Split goes here/)).toBeInTheDocument();
  await user.keyboard("j");
  // Still on the same suggestion: j moved the split point, not the cursor.
  expect(screen.getByTestId("location")).toHaveTextContent("/review?id=2");
  await user.keyboard("{Enter}");
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/review/candidates/2/split")).toEqual({
      after_leg_id: 32,
    }),
  );
  expect(
    await screen.findByText("Split into “Synthetic trip two” and “Synthetic trip two (2)”."),
  ).toBeInTheDocument();
});

test("a one-leg suggestion can't be split; a split the server refuses says why", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt(
    "/review?id=3",
    [
      ...routes(),
      {
        method: "POST",
        path: "/api/v1/review/candidates/1/split",
        status: 422,
        body: { detail: "only a candidate made of legs and stops can be split or merged here" },
      },
    ],
    MEMBER,
  );
  await current();
  await user.keyboard("s");
  expect(
    await screen.findByText(/has only one leg: there is nothing to split/),
  ).toBeInTheDocument();
  expect(requests(fetchMock).some((r) => r.includes("/split"))).toBe(false);
  await user.keyboard("kk");
  await user.click(within(await current()).getByRole("button", { name: "Split after leg 1" }));
  expect(
    await screen.findByText(/Only a candidate made of legs and stops can be split/),
  ).toBeInTheDocument();
});

test("Enter and o open the suggestion's trip page", async () => {
  const user = userEvent.setup();
  renderAt("/review?id=2", routes(), MEMBER);
  await current();
  await user.keyboard("o");
  expect(screen.getByTestId("location")).toHaveTextContent("/trips/2");
});

test("flags: what changed in plain words; Mark reviewed resolves one, a sheet's opens its changes", async () => {
  const user = userEvent.setup();
  const sheet: FlagOut = {
    id: 8,
    trip_id: 40,
    trip_title: "Synthetic sheet trip",
    trip_status: "confirmed",
    reason: "source_changed",
    details: {
      source: "trip_sheet",
      diff: {
        trip: [{ field: "notes", old: "a", new: "b" }],
        stops: { added: [{ name: "x" }], changed: [], kept: [] },
        legs: { added: [], changed: [], kept: [] },
        people_added: [],
        tags_added: [],
      },
    },
    created_at: "2026-12-01T10:00:00Z",
    resolved_at: null,
  };
  const history: FlagOut = {
    ...sheet,
    id: 9,
    trip_id: 41,
    trip_title: "Synthetic road trip",
    details: { detection_run: 3, history: "changed" },
  };
  const { fetchMock } = renderAt(
    "/review",
    [
      ...routes({ flags: [sheet, history] }),
      {
        method: "POST",
        path: "/api/v1/review/flags/9/resolve",
        body: { ...history, resolved_at: "2026-12-06T00:00:00Z" },
      },
      { path: "/api/v1/review/flags/8/sheet", body: { ...SHEET_REVIEW, flag_id: 8 } },
    ],
    MEMBER,
  );
  const flags = await screen.findByRole("region", { name: "Changed since you confirmed" });
  const first = within(flags).getByRole("listitem", { name: "Flag on Synthetic sheet trip" });
  expect(first).toHaveTextContent(
    "A trip spreadsheet you imported says something else than this trip: notes; 1 stop added.",
  );
  expect(first).toHaveTextContent("Its source changed");
  expect(
    within(flags).getByRole("listitem", { name: "Flag on Synthetic road trip" }),
  ).toHaveTextContent("Your location history during this trip changed");
  expect(within(first).queryByRole("button", { name: /^Mark reviewed/ })).not.toBeInTheDocument();
  await user.click(
    within(flags).getByRole("button", { name: "Mark reviewed: Synthetic road trip" }),
  );
  await waitFor(() => expect(requests(fetchMock)).toContain("POST /api/v1/review/flags/9/resolve"));
  await user.click(
    within(first).getByRole("button", { name: "Review the sheet's changes: Synthetic sheet trip" }),
  );
  expect(await within(first).findByTestId("sheet-apply")).toHaveTextContent("Title: Old → New");
});

test("?trip= opens that trip's sheet flag (the trip page links there)", async () => {
  const sheet: FlagOut = {
    id: 8,
    trip_id: 40,
    trip_title: "Synthetic sheet trip",
    trip_status: "confirmed",
    reason: "source_changed",
    details: { source: "trip_sheet", diff: {} },
    created_at: "2026-12-01T10:00:00Z",
    resolved_at: null,
  };
  renderAt(
    "/review?trip=40",
    [
      ...routes({ flags: [sheet] }),
      { path: "/api/v1/review/flags/8/sheet", body: { ...SHEET_REVIEW, flag_id: 8 } },
    ],
    MEMBER,
  );
  expect(await screen.findByTestId("sheet-apply")).toHaveTextContent("Apply all changes");
});

test("Detect again queues detection; without a confirmed home it says nothing will be found", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt(
    "/review",
    [
      ...routes({ list: [], homes: [] }),
      { method: "POST", path: "/api/v1/review/detect", status: 202, body: { queued: true } },
    ],
    MEMBER,
  );
  expect(await screen.findByText("Nothing to review.")).toBeInTheDocument();
  expect(await screen.findByTestId("no-home")).toHaveTextContent(/Nothing is found without a home/);
  expect(screen.getByRole("link", { name: "Confirm or add your homes" })).toHaveAttribute(
    "href",
    "/homes",
  );
  expect(requests(fetchMock)).toContain("GET /api/v1/home-periods?person=3&status=confirmed");
  await user.click(screen.getByRole("button", { name: "Detect again" }));
  expect(await screen.findByText(/Looking for trips in all your history/)).toBeInTheDocument();
  expect(requests(fetchMock)).toContain("POST /api/v1/review/detect");
});

test("an account without a person gets the no-home note without asking for homes", async () => {
  const { fetchMock } = renderAt("/review", routes({ list: [] }), { ...ME } as MeOut);
  expect(await screen.findByTestId("no-home")).toBeInTheDocument();
  expect(requests(fetchMock).some((r) => r.includes("home-periods"))).toBe(false);
});

test("the flights filter narrows the queue and offers every suggestion again", async () => {
  const { fetchMock } = renderAt("/review?source=flight_import", routes({ list: [THIRD] }), MEMBER);
  expect(await screen.findByText(/Showing: Grouped from imported flights/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Show every suggestion" })).toHaveAttribute(
    "href",
    "/review",
  );
  expect(requests(fetchMock)).toContain(
    "GET /api/v1/review/candidates?limit=500&source=flight_import",
  );
});

test("the map preview draws the suggestion under the cursor and its neighbours", async () => {
  const map: TripMapOut = {
    trips: [],
    stops: [
      { id: 21, trip_id: 2, kind: "lodging", name: "Denver", lon: -105, lat: 39.7 },
      { id: 22, trip_id: 9, kind: "visit", name: "Elsewhere", lon: -90, lat: 30 },
    ],
    legs: [1, 2, 3, 9].map((tripId) => ({
      id: 100 + tripId,
      trip_id: tripId,
      sequence: 1,
      mode: "drive",
      coordinates: [
        [-99.3, 38.9],
        [-105, 39.7],
      ],
      routed: true,
    })),
    truncated: false,
  };
  const { fetchMock } = renderAt(
    "/review?id=2",
    [{ path: "/api/v1/trips/map", body: map }, ...routes()],
    MEMBER,
  );
  await waitFor(() =>
    expect(screen.getByTestId("source-review-legs")).toHaveAttribute("data-features", "3"),
  );
  expect(screen.getByTestId("source-review-stops")).toHaveAttribute("data-features", "1");
  expect(requests(fetchMock)).toContain("GET /api/v1/trips/map?status=candidate");
});

test("a phone shows the same list and buttons, without the map preview or key hints", async () => {
  setDesktopMedia(false);
  renderAt("/review", routes(), MEMBER);
  const card = await current();
  expect(within(card).getByRole("button", { name: "Accept" })).toBeInTheDocument();
  expect(screen.queryByTestId("review-keys")).not.toBeInTheDocument();
  expect(screen.queryByTestId("source-review-legs")).not.toBeInTheDocument();
});

test("viewers have nothing to review", async () => {
  const { fetchMock } = renderAt("/review", routes(), { ...ME, role: "viewer" } as MeOut);
  expect(await screen.findByText(/Viewers have no location history/)).toBeInTheDocument();
  expect(requests(fetchMock).some((r) => r.includes("/review/"))).toBe(false);
});

test("the map preview fetches again when the candidate under the cursor isn't on it yet", async () => {
  const { fetchMock } = renderAt("/review", routes(), MEMBER);
  await current();
  await waitFor(() =>
    expect(
      requests(fetchMock).filter((r) => r === "GET /api/v1/trips/map?status=candidate").length,
    ).toBe(2),
  );
});

test("detection settings: defaults in the user's unit, checked before saving, then saved and detected again", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt(
    "/review",
    [
      ...routes({ list: [] }),
      {
        method: "PUT",
        path: "/api/v1/review/settings",
        body: { ...SETTINGS, customized: true, queued: true },
      },
    ],
    MEMBER,
  );
  const panel = await screen.findByTestId("detection-settings");
  await user.click(within(panel).getByText("Detection settings"));
  const radius = await within(panel).findByLabelText("Home radius (mi)");
  expect(radius).toHaveValue("0.5");
  expect(within(panel).getByLabelText("Stop: size (ft)")).toHaveValue("656");
  expect(panel).toHaveTextContent("Default: 50 mi.");
  await user.clear(radius);
  await user.type(radius, "9");
  await user.clear(within(panel).getByLabelText("From"));
  await user.type(within(panel).getByLabelText("From"), "06:00");
  await user.click(within(panel).getByRole("button", { name: "Save and detect again" }));
  expect(await within(panel).findByText("Between 0.07 and 6.21 mi.")).toBeInTheDocument();
  expect(within(panel).getByText(/The night ends after it starts/)).toBeInTheDocument();
  expect(requests(fetchMock)).not.toContain("PUT /api/v1/review/settings");
  await user.click(within(panel).getByRole("button", { name: "Use the defaults" }));
  await user.clear(within(panel).getByLabelText("Home radius (mi)"));
  await user.type(within(panel).getByLabelText("Home radius (mi)"), "1");
  await user.click(within(panel).getByRole("button", { name: "Save and detect again" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "PUT", "/api/v1/review/settings")).toEqual({
      values: { ...DEFAULTS, home_radius_m: 1609.344 },
      detect: true,
    }),
  );
  expect(await within(panel).findByText(/Saved. Looking for trips again/)).toBeInTheDocument();
});

test("a suggestion overlapping a trip of yours can be added to it (button or Shift+A)", async () => {
  const user = userEvent.setup();
  const overlapping = candidate({
    id: 7,
    title: "Synthetic detected",
    suggested_for: [
      { id: 40, title: "Synthetic typed trip", start_date: "2019-06-05", end_date: "2019-06-07" },
    ],
  });
  const { fetchMock } = renderAt(
    "/review?id=7",
    [
      ...routes({ list: [overlapping] }),
      {
        method: "POST",
        path: "/api/v1/review/candidates/7/attach",
        body: { trip_id: 40, legs_added: 2, stops_added: 1 },
      },
    ],
    MEMBER,
  );
  const card = await current();
  const note = within(card).getByLabelText("Overlaps a trip of yours");
  expect(note).toHaveTextContent("Overlaps your trip Synthetic typed trip");
  expect(within(note).getByRole("link", { name: "Synthetic typed trip" })).toHaveAttribute(
    "href",
    "/trips/40",
  );
  expect(within(note).getByRole("button", { name: "Add to Synthetic typed trip" })).toBeEnabled();
  await user.keyboard("A");
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/review/candidates/7/attach")).toEqual({
      trip_id: 40,
    }),
  );
  expect(
    await screen.findByText("Added 2 legs and 1 stop to “Synthetic typed trip”."),
  ).toBeInTheDocument();
});

test("Shift+A does nothing on a suggestion that overlaps no trip of yours", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt("/review?id=1", routes(), MEMBER);
  await current();
  await user.keyboard("A");
  expect(requests(fetchMock).some((r) => r.includes("/attach"))).toBe(false);
});

test("lists trips that look like another one, each with what the caller may do (item 34)", async () => {
  const trip = (id: number, title: string, mine: boolean) => ({
    id,
    title,
    start_date: "2024-05-01",
    end_date: "2024-05-03",
    visibility: "participants",
    owner: mine
      ? { id: 1, display_name: "Synthetic Member" }
      : { id: 2, display_name: "Synthetic Owner" },
    is_owner: mine,
    created_at: `2024-05-0${id % 9}T10:00:00Z`,
  });
  const duplicates: TripDuplicateOut[] = [
    {
      trip: trip(12, "Synthetic weekend (sheet)", true),
      other: trip(11, "Synthetic weekend", true),
      overlap_days: 3,
      reason: "owner",
      shared_people: [],
      action: "merge",
      earlier: true,
    },
    {
      trip: trip(12, "Synthetic weekend (sheet)", true),
      other: trip(13, "Synthetic family weekend", false),
      overlap_days: 2,
      reason: "people",
      shared_people: [{ id: 3, display_name: "Synthetic Member" }],
      action: "join",
      earlier: false,
    },
  ];
  renderAt("/review", routes({ duplicates }), MEMBER);
  const section = await screen.findByRole("region", { name: "Possible duplicates" });
  expect(within(section).getByRole("heading", { name: "Possible duplicates (2)" })).toBeTruthy();
  expect(within(section).getByRole("link", { name: "Merge…" }).getAttribute("href")).toBe(
    "/trips/12/merge?with=11",
  );
  expect(
    within(section)
      .getByRole("link", { name: "Add this trip to Synthetic Owner's trip…" })
      .getAttribute("href"),
  ).toBe("/trips/12/merge?with=13");
});
