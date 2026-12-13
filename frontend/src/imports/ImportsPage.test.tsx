import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { pickFiles } from "../platform/files";
import { ME } from "../test/fetch";
import { renderAt } from "../test/render";
import { makeBatch } from "../test/sheets";
import { uploadFile } from "../upload/chunkedUpload";

vi.mock("../platform/files", () => ({ pickFiles: vi.fn(), saveFile: vi.fn() }));
vi.mock("../upload/chunkedUpload", () => ({ uploadFile: vi.fn() }));

const IMPORTS = {
  path: "/api/v1/imports",
  body: [
    makeBatch({ id: 5, status: "preview", original_name: "synthetic-trips.xlsx" }),
    makeBatch({ id: 4, kind: "google_timeline", status: "done", original_name: "Timeline.json" }),
    makeBatch({ id: 3, status: "done", original_name: "older-trips.xlsx" }),
  ],
};

test("lists the caller's spreadsheet imports and links the template", async () => {
  renderAt("/imports", [IMPORTS]);
  const link = await screen.findByRole("link", { name: /synthetic-trips.xlsx/ });
  expect(link).toHaveAttribute("href", "/imports/5");
  expect(link).toHaveTextContent("Waiting for you to check and import");
  expect(screen.getByRole("link", { name: /older-trips.xlsx/ })).toHaveTextContent("Imported");
  // Timeline imports live on the History page.
  expect(screen.queryByText("Timeline.json")).toBeNull();
  expect(screen.getByRole("link", { name: "Download the template (.xlsx)" })).toHaveAttribute(
    "href",
    "/api/v1/trips/sheet-template.xlsx",
  );
});

test("an uploaded sheet opens its preview", async () => {
  const user = userEvent.setup();
  const file = new File(["synthetic"], "synthetic-trips.xlsx");
  vi.mocked(pickFiles).mockResolvedValue([file]);
  vi.mocked(uploadFile).mockResolvedValue(makeBatch({ id: 7, status: "queued" }));
  renderAt("/imports", [IMPORTS, { path: "/api/v1/imports/7", body: makeBatch({ id: 7 }) }]);
  await user.click(await screen.findByRole("button", { name: /Upload a trip spreadsheet/ }));
  await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/imports/7"));
  expect(uploadFile).toHaveBeenCalledWith(file, "trip_sheet", expect.any(Function));
});

test("only .xlsx files are uploaded", async () => {
  const user = userEvent.setup();
  vi.mocked(uploadFile).mockClear();
  vi.mocked(pickFiles).mockResolvedValue([new File(["x"], "trips.ods")]);
  renderAt("/imports", [IMPORTS]);
  await user.click(await screen.findByRole("button", { name: /Upload a trip spreadsheet/ }));
  expect(await screen.findByText(/Choose an .xlsx file/)).toBeInTheDocument();
  expect(uploadFile).not.toHaveBeenCalled();
});

const FLIGHTY_HEADER =
  "Date,Airline,Flight,From,To,Canceled,Diverted To,Gate Departure (Scheduled),Take off (Actual)";
const FLIGHT_IMPORTS = {
  path: "/api/v1/imports",
  body: [
    makeBatch({
      id: 9,
      kind: "flighty",
      status: "done",
      original_name: "synthetic-flighty.csv",
      summary: {
        rows: 10,
        unmatched: 2,
        skipped: 1,
        records: { new: 10, changed: 0, identical: 0 },
      },
    }),
    makeBatch({
      id: 8,
      kind: "myflightradar24",
      status: "done",
      original_name: "synthetic-mfr24.csv",
      summary: { rows: 13, unmatched: 0, records: { new: 0, changed: 0, identical: 13 } },
    }),
    makeBatch({
      id: 6,
      kind: "myflightradar24",
      status: "done",
      original_name: "synthetic-again.csv",
      summary: {
        rows: 3,
        records: { new: 0, changed: 3, identical: 0 },
        grouping: { trips_flagged: 1, not_your_trip: 2 },
      },
    }),
    makeBatch({
      id: 7,
      kind: "flighty",
      status: "failed",
      original_name: "wrong.csv",
      error: "FormatError: not a Flighty export: missing column(s) from",
    }),
    makeBatch({ id: 4, kind: "google_timeline", status: "done", original_name: "Timeline.json" }),
  ],
};

test("lists flight imports with their outcome, apart from other kinds", async () => {
  renderAt("/imports", [FLIGHT_IMPORTS]);
  const flighty = (await screen.findByText("synthetic-flighty.csv")).closest("li");
  expect(flighty).toHaveTextContent("Flighty");
  expect(flighty).toHaveTextContent("10 flights read, 2 need attention, 1 skipped (cancelled)");
  expect(flighty).toHaveTextContent("10 new, 0 updated");
  expect(screen.getByText("synthetic-mfr24.csv").closest("li")).toHaveTextContent("nothing new");
  expect(screen.getByText("synthetic-again.csv").closest("li")).toHaveTextContent(
    "0 new, 3 updated, 1 trip(s) sent to review, 2 on trips no longer yours, left as they are",
  );
  expect(screen.getByText("wrong.csv").closest("li")).toHaveTextContent("not a Flighty export");
  expect(screen.queryByText("Timeline.json")).toBeNull();
});

test("a flight export is uploaded as the format its header names", async () => {
  const user = userEvent.setup();
  const file = new File([`${FLIGHTY_HEADER}\n2023-05-14,UAL,1234,MCI,DEN,false,,,`], "export.csv");
  vi.mocked(pickFiles).mockResolvedValue([file]);
  vi.mocked(uploadFile).mockClear();
  vi.mocked(uploadFile).mockResolvedValue(makeBatch({ id: 11, kind: "flighty", status: "queued" }));
  renderAt("/imports", [FLIGHT_IMPORTS]);
  await user.click(await screen.findByRole("button", { name: /Upload a flight export/ }));
  await waitFor(() =>
    expect(uploadFile).toHaveBeenCalledWith(file, "flighty", expect.any(Function)),
  );
});

test("the chosen format wins over the header", async () => {
  const user = userEvent.setup();
  const file = new File(["Date,Origin,Destination\n2020-01-01,A,B"], "export.csv");
  vi.mocked(pickFiles).mockResolvedValue([file]);
  vi.mocked(uploadFile).mockClear();
  vi.mocked(uploadFile).mockResolvedValue(makeBatch({ id: 12, kind: "myflightradar24" }));
  renderAt("/imports", [FLIGHT_IMPORTS]);
  await user.selectOptions(
    await screen.findByRole("combobox", { name: "Format" }),
    "MyFlightRadar24",
  );
  expect(screen.getByText(/MyFlightRadar24: your profile/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /Upload a flight export/ }));
  await waitFor(() =>
    expect(uploadFile).toHaveBeenCalledWith(file, "myflightradar24", expect.any(Function)),
  );
});

test("a file whose format can't be told asks for a choice and uploads nothing", async () => {
  const user = userEvent.setup();
  vi.mocked(pickFiles).mockResolvedValue([new File(["a,b\n1,2"], "export.csv")]);
  vi.mocked(uploadFile).mockClear();
  renderAt("/imports", [FLIGHT_IMPORTS]);
  await user.click(await screen.findByRole("button", { name: /Upload a flight export/ }));
  expect(
    await screen.findByText(/Couldn't tell which app this file came from/),
  ).toBeInTheDocument();
  expect(uploadFile).not.toHaveBeenCalled();
});

test("only .csv flight exports are uploaded", async () => {
  const user = userEvent.setup();
  vi.mocked(pickFiles).mockResolvedValue([new File(["x"], "export.xlsx")]);
  vi.mocked(uploadFile).mockClear();
  renderAt("/imports", [FLIGHT_IMPORTS]);
  await user.click(await screen.findByRole("button", { name: /Upload a flight export/ }));
  expect(await screen.findByText(/Choose the .csv file/)).toBeInTheDocument();
  expect(uploadFile).not.toHaveBeenCalled();
});

test("viewers can't import", async () => {
  renderAt("/imports", [IMPORTS], { ...ME, role: "viewer" } as typeof ME);
  expect(await screen.findByText("Viewers can't import trips.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Upload/ })).toBeNull();
});

test("the trip list links to the imports page", async () => {
  renderAt("/trips", [
    { path: "/api/v1/trips", body: { count: 0, items: [] } },
    { path: "/api/v1/trips/map", body: { stops: [], legs: [] } },
  ]);
  expect(await screen.findByRole("link", { name: "Import" })).toHaveAttribute("href", "/imports");
});
