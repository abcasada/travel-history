import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { WatchedFolder } from "./WatchedFolder";

const FILE = { name: "Timeline.json", size: 2_500_000, modified_ms: Date.UTC(2026, 0, 2) };

function inDesktop(watchFolder: string | null, files = [FILE]) {
  const invoke = vi.fn(async (cmd: string) => {
    switch (cmd) {
      case "desktop_info":
        return { version: "0.1.0", watchFolder, globalShortcut: false, globalShortcutKeys: "K" };
      case "watch_list":
        return files;
      case "watch_choose":
        return {
          version: "0.1.0",
          watchFolder: "Exports",
          globalShortcut: false,
          globalShortcutKeys: "K",
        };
      default:
        return null;
    }
  });
  Object.assign(window, { __TAURI_INTERNALS__: { invoke } });
  return invoke;
}

afterEach(() => {
  delete (window as Window & { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__;
});

test("a browser shows nothing", () => {
  const { container } = render(<WatchedFolder busy={false} onImport={vi.fn()} />);
  expect(container).toBeEmptyDOMElement();
});

test("off until a folder is picked in the native dialog", async () => {
  const invoke = inDesktop(null);
  render(<WatchedFolder busy={false} onImport={vi.fn()} />);
  await userEvent.click(await screen.findByRole("button", { name: "Watch a folder…" }));
  expect(invoke).toHaveBeenCalledWith("watch_choose", undefined);
  expect(await screen.findByText(/Watching “Exports”/)).toBeInTheDocument();
});

test("a new export is imported only on a click, then not offered again", async () => {
  const invoke = inDesktop("Downloads");
  const onImport = vi.fn(async () => true);
  render(<WatchedFolder busy={false} onImport={onImport} />);
  expect(await screen.findByText(/Watching “Downloads”/)).toBeInTheDocument();
  expect(await screen.findByText("Timeline.json")).toBeInTheDocument();
  expect(onImport).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: "Import" }));
  await waitFor(() =>
    expect(invoke).toHaveBeenCalledWith("watch_handled", {
      entry: { name: "Timeline.json", size: FILE.size, modifiedMs: FILE.modified_ms },
    }),
  );
  const [blob] = onImport.mock.calls[0] as unknown as [{ name: string; size: number }];
  expect(blob.name).toBe("Timeline.json");
  expect(blob.size).toBe(FILE.size);
});

test("a failed upload leaves the export offered", async () => {
  const invoke = inDesktop("Downloads");
  render(<WatchedFolder busy={false} onImport={async () => false} />);
  await userEvent.click(await screen.findByRole("button", { name: "Import" }));
  await waitFor(() => expect(invoke.mock.calls.filter(([c]) => c === "watch_list").length).toBe(2));
  expect(invoke).not.toHaveBeenCalledWith("watch_handled", expect.anything());
});
