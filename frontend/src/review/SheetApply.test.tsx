/** "Apply the sheet version" on a trip-sheet review flag (item 43g, D-280): every change ticked,
 * removals never; a leg takes the new stop it needs; apply all, some or none; a stale look is
 * refused and looked at again; a newer sheet points at its flag. Synthetic data only. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { FlagOut, MeOut, SheetFlagReviewOut } from "../api/generated";
import { hasUnsavedInput } from "../auth/unsaved";
import { ME } from "../test/fetch";
import { lastBody, renderAt, requests } from "../test/render";
import { applyLabel } from "./SheetApply";
import { allPicks, toggle } from "./sheetApply";

const MEMBER = { ...ME, person_id: 3 } as MeOut;

const FLAG: FlagOut = {
  id: 8,
  trip_id: 40,
  trip_title: "Synthetic sheet trip",
  trip_status: "confirmed",
  reason: "source_changed",
  details: { source: "trip_sheet", diff: {} },
  created_at: "2026-12-01T10:00:00Z",
  resolved_at: null,
};

const LAKE = "label:lake";
const NEW_LEG = "leg|drive|label:springs|label:lake|2015-06-13|1";

const REVIEW: SheetFlagReviewOut = {
  flag_id: 8,
  trip_id: 40,
  trip_title: "Synthetic sheet trip",
  state: "current",
  message: "",
  newer_flag_id: null,
  tab: "Loop",
  original_name: "v2.xlsx",
  imported_at: "2026-12-01T10:00:00Z",
  trip_updated_at: "2026-12-01T09:00:00.123Z",
  trip_changed: false,
  diff: {
    trip: [{ field: "notes", old: "In the app", new: "From the sheet" }],
    people_added: ["Pat Synth"],
    tags_added: [],
    stops: {
      added: [{ row: 10, name: "Twin Synth", sheet_key: LAKE, changes: [] }],
      changed: [
        {
          row: 9,
          name: "Fernhill Synth",
          sheet_key: "label:springs",
          stop_id: 31,
          changes: [{ field: "notes", old: "a", new: "b" }],
        },
      ],
      kept: [{ name: "Old Town Synth", stop_id: 32, changes: [] }],
    },
    legs: {
      added: [{ row: 15, name: "Fernhill Synth → Twin Synth", mode: "drive", sheet_key: NEW_LEG }],
      changed: [],
      kept: [{ name: "Fernhill Synth → Old Town Synth", mode: "drive", leg_id: 52, changes: [] }],
    },
  },
  leg_needs: { [NEW_LEG]: [LAKE] },
  unknown_people: ["Pat Synth"],
};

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
const SETTINGS = { values: DEFAULTS, defaults: DEFAULTS, bounds: {}, customized: false };

const APPLIED = {
  flag: { ...FLAG, resolved_at: "2026-12-07T00:00:00Z" },
  applied: {},
  declined: {},
  resolved_flag_ids: [8],
};

function routes(
  review: SheetFlagReviewOut = REVIEW,
  apply: { status?: number; body: unknown } = { body: APPLIED },
) {
  return [
    { path: "/api/v1/review/candidates", body: [] },
    { path: "/api/v1/review/flags", body: [FLAG] },
    { path: "/api/v1/home-periods", body: [] },
    { path: "/api/v1/review/settings", body: SETTINGS },
    { path: "/api/v1/trips/duplicates", body: [] },
    { path: "/api/v1/review/flags/8/sheet", body: review },
    { method: "POST", path: "/api/v1/review/flags/8/apply-sheet", ...apply },
    { method: "POST", path: "/api/v1/review/flags/8/resolve", body: APPLIED.flag },
  ];
}

const panel = () => screen.findByTestId("sheet-apply");
const box = (root: HTMLElement, name: RegExp) => within(root).getByRole("checkbox", { name });

test("every change starts ticked, removals don't; Apply all sends them with seen", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt("/review?flag=8", routes(), MEMBER);
  const root = await panel();
  expect(root).toHaveTextContent("Tab “Loop” of v2.xlsx");
  expect(box(root, /Notes: In the app → From the sheet/)).toBeChecked();
  expect(box(root, /Pat Synth$/)).toBeChecked();
  expect(box(root, /Twin Synth\s*$/)).toBeChecked();
  expect(box(root, /Fernhill Synth → Twin Synth/)).toBeChecked();
  expect(box(root, /Remove the stop Old Town Synth/)).not.toBeChecked();
  expect(box(root, /Remove the leg Drive/)).not.toBeChecked();
  expect(box(root, /Create these people/)).not.toBeChecked();
  expect(root).toHaveTextContent("Needs the new stop Twin Synth (ticked with it)");
  expect(hasUnsavedInput()).toBe(false);
  await user.click(within(root).getByRole("button", { name: "Apply all changes" }));
  await waitFor(() =>
    expect(requests(fetchMock)).toContain("POST /api/v1/review/flags/8/apply-sheet"),
  );
  const body = lastBody(fetchMock, "POST", "/api/v1/review/flags/8/apply-sheet");
  expect(body).toMatchObject({
    seen: "2026-12-01T09:00:00.123Z",
    trip_fields: ["notes"],
    people: ["Pat Synth"],
    stops: expect.arrayContaining([LAKE, "label:springs"]),
    legs: [NEW_LEG],
    remove_stops: [],
    remove_legs: [],
    create_people: false,
  });
});

test("picking some: unticking a new stop unticks the leg that needs it; unsaved choices hold", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt("/review?flag=8", routes(), MEMBER);
  const root = await panel();
  await user.click(box(root, /Twin Synth\s*$/));
  expect(box(root, /Fernhill Synth → Twin Synth/)).not.toBeChecked();
  expect(hasUnsavedInput()).toBe(true);
  await user.click(box(root, /Pat Synth$/));
  await user.click(within(root).getByRole("button", { name: "Apply 2 changes" }));
  const body = await waitFor(() => {
    const sent = lastBody(fetchMock, "POST", "/api/v1/review/flags/8/apply-sheet");
    expect(sent).toBeDefined();
    return sent;
  });
  expect(body).toMatchObject({
    trip_fields: ["notes"],
    people: [],
    stops: ["label:springs"],
    legs: [],
  });
  // Ticking the leg again brings its stop back.
  await user.click(box(root, /Fernhill Synth → Twin Synth/));
  expect(box(root, /Twin Synth\s*$/)).toBeChecked();
});

test("removal is ticked row by row and asked about first", async () => {
  const user = userEvent.setup();
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  const { fetchMock } = renderAt("/review?flag=8", routes(), MEMBER);
  const root = await panel();
  await user.click(box(root, /Remove the stop Old Town Synth/));
  await user.click(
    within(root).getByRole("button", { name: "Apply all changes and remove 1 row" }),
  );
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining("Remove 1 stop or leg"));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/review/flags/8/apply-sheet")).toMatchObject({
      remove_stops: [32],
      remove_legs: [],
    }),
  );
  confirm.mockRestore();
});

test("Keep the app's version applies nothing", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt("/review?flag=8", routes(), MEMBER);
  const root = await panel();
  await user.click(within(root).getByRole("button", { name: "Keep the app's version" }));
  await waitFor(() =>
    expect(lastBody(fetchMock, "POST", "/api/v1/review/flags/8/apply-sheet")).toMatchObject({
      trip_fields: [],
      people: [],
      tags: [],
      stops: [],
      legs: [],
    }),
  );
});

test("a stale look is refused: says so and looks again", async () => {
  const user = userEvent.setup();
  const { fetchMock } = renderAt(
    "/review?flag=8",
    routes(REVIEW, {
      status: 409,
      body: { detail: "the trip changed", state: "trip_changed", newer_flag_id: null },
    }),
    MEMBER,
  );
  const root = await panel();
  await user.click(within(root).getByRole("button", { name: "Apply all changes" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "The trip changed since you opened this.",
  );
  await waitFor(() =>
    expect(
      requests(fetchMock).filter((r) => r === "GET /api/v1/review/flags/8/sheet").length,
    ).toBeGreaterThan(1),
  );
});

test("the trip changed after the flag, and a newer sheet replaced it", async () => {
  renderAt("/review?flag=8", routes({ ...REVIEW, trip_changed: true }), MEMBER);
  expect(await screen.findByTestId("trip-changed")).toHaveTextContent(
    "compares the sheet with the trip as it is now",
  );
});

test("a newer sheet points at its flag and can be marked reviewed", async () => {
  const user = userEvent.setup();
  const newer: SheetFlagReviewOut = {
    ...REVIEW,
    state: "newer_sheet",
    message: "A newer spreadsheet for this trip was imported since; review that one instead.",
    newer_flag_id: 12,
    diff: null,
    leg_needs: {},
  };
  const { fetchMock } = renderAt("/review?flag=8", routes(newer), MEMBER);
  const root = await panel();
  expect(root).toHaveTextContent("A newer spreadsheet");
  expect(within(root).getByRole("link", { name: "Open the newer one" })).toHaveAttribute(
    "href",
    "/review?flag=12",
  );
  expect(within(root).queryByRole("checkbox")).not.toBeInTheDocument();
  await user.click(within(root).getByRole("button", { name: "Mark reviewed" }));
  await waitFor(() => expect(requests(fetchMock)).toContain("POST /api/v1/review/flags/8/resolve"));
});

test("pure helpers: labels and leg/stop links", () => {
  expect(applyLabel(5, 0, 5)).toBe("Apply all changes");
  expect(applyLabel(1, 0, 5)).toBe("Apply 1 change");
  expect(applyLabel(0, 2, 5)).toBe("Remove 2 rows");
  const start = allPicks(REVIEW);
  const noLake = toggle(start, "stops", LAKE, false, REVIEW);
  expect([...noLake.legs]).toEqual([]);
  const back = toggle(noLake, "legs", NEW_LEG, true, REVIEW);
  expect(back.stops.has(LAKE)).toBe(true);
});
