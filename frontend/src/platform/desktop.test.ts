import { desktopInvoke, isDesktop } from "./desktop";
import { canWatchFolders, saveFile, WATCH_READ_BYTES, watchedBlob } from "./files";
import { installMethod } from "./install";
import { notifyHere, pushSupport } from "./notifications";
import { globalShortcutAvailable, setGlobalShortcut } from "./shortcuts";

type Invoke = (cmd: string, args?: Record<string, unknown>) => Promise<unknown>;

/** Pretend to be inside the desktop app (D-470): Tauri injects `__TAURI_INTERNALS__`. */
function inDesktop(invoke: Invoke) {
  const spy = vi.fn(invoke);
  Object.assign(window, { __TAURI_INTERNALS__: { invoke: spy } });
  return spy;
}

afterEach(() => {
  delete (window as Window & { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__;
  vi.restoreAllMocks();
});

describe("in a browser (the PWA, unchanged)", () => {
  test("no wrapper is detected and nothing desktop is offered", () => {
    expect(isDesktop()).toBe(false);
    expect(canWatchFolders()).toBe(false);
    expect(globalShortcutAvailable()).toBe(false);
    expect(installMethod()).toBe("unsupported");
    expect(pushSupport()).not.toBe("desktop");
  });

  test("saving a report downloads it through a link", () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    URL.createObjectURL = vi.fn(() => "blob:report");
    URL.revokeObjectURL = vi.fn();
    saveFile("report.csv", "a,b", "text/csv");
    expect(click).toHaveBeenCalledTimes(1);
  });

  test("desktop commands refuse outside the app", async () => {
    await expect(desktopInvoke("desktop_info")).rejects.toThrow("Not in the desktop app.");
  });

  test("a half-made bridge (no invoke) is not the app", () => {
    Object.assign(window, { __TAURI_INTERNALS__: {} });
    expect(isDesktop()).toBe(false);
  });
});

describe("in the desktop app", () => {
  test("the adapters pick the wrapper's implementations", () => {
    inDesktop(async () => null);
    expect(isDesktop()).toBe(true);
    expect(canWatchFolders()).toBe(true);
    expect(globalShortcutAvailable()).toBe(true);
    expect(installMethod()).toBe("installed");
    expect(pushSupport()).toBe("desktop");
  });

  test("saving a report goes to the native save dialog, not a download", async () => {
    const invoke = inDesktop(async () => true);
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    saveFile("report.csv", "a,b", "text/csv");
    expect(invoke).toHaveBeenCalledWith("save_file", { name: "report.csv", content: "a,b" });
    expect(click).not.toHaveBeenCalled();
  });

  test("notifications are native", async () => {
    const invoke = inDesktop(async () => null);
    await notifyHere("Timeline uploaded", "Timeline.json is being imported.");
    expect(invoke).toHaveBeenCalledWith("notify", {
      title: "Timeline uploaded",
      body: "Timeline.json is being imported.",
    });
  });

  test("the global shortcut is switched by the app, keys chosen by it", async () => {
    const invoke = inDesktop(async () => ({ globalShortcut: true }));
    await setGlobalShortcut(true);
    expect(invoke).toHaveBeenCalledWith("set_global_shortcut", { enabled: true });
  });

  test("the wrapper's refusal sentence reaches the page", async () => {
    inDesktop(async () => {
      throw "Not allowed from this page.";
    });
    await expect(desktopInvoke("desktop_info")).rejects.toThrow("Not allowed from this page.");
  });

  test("a watched file is read in bounded pieces, only for the slice asked", async () => {
    const content = new Uint8Array(WATCH_READ_BYTES + 5).map((_, i) => i % 251);
    const invoke = inDesktop(async (_cmd, args) => {
      const { offset, length } = args as { offset: number; length: number };
      const part = content.subarray(offset, offset + Math.min(length, WATCH_READ_BYTES));
      return encode(part);
    });
    const file = watchedBlob({ name: "Timeline.json", size: content.length, modified_ms: 1 });
    expect(file.size).toBe(content.length);
    expect(file.name).toBe("Timeline.json");

    const head = new Uint8Array(await file.slice(0, 10).arrayBuffer());
    expect([...head]).toEqual([...content.subarray(0, 10)]);
    expect(invoke).toHaveBeenLastCalledWith("watch_read", {
      name: "Timeline.json",
      offset: 0,
      length: 10,
    });

    invoke.mockClear();
    const whole = new Uint8Array(await file.slice(0, content.length).arrayBuffer());
    expect(whole.length).toBe(content.length);
    expect(whole[WATCH_READ_BYTES + 4]).toBe(content[WATCH_READ_BYTES + 4]);
    expect(invoke.mock.calls.map(([, args]) => args)).toEqual([
      { name: "Timeline.json", offset: 0, length: WATCH_READ_BYTES },
      { name: "Timeline.json", offset: WATCH_READ_BYTES, length: 5 },
    ]);

    // Past the end: clamped to the file.
    expect(
      (await file.slice(content.length - 2, content.length + 100).arrayBuffer()).byteLength,
    ).toBe(2);
  });
});

function encode(bytes: Uint8Array): string {
  let binary = "";
  for (let i = 0; i < bytes.length; i += 8192) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
  }
  return btoa(binary);
}
