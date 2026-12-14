/**
 * File access adapter (PLAN.md §19.2). The PWA uses a file picker and downloads; the desktop
 * wrapper (D-470) saves through a native save dialog and can watch one folder the person picks
 * for new Timeline exports. Picking files stays `<input type=file>` everywhere: inside the
 * wrapper the webview already shows the system's own open dialog.
 */
import { type DesktopInfo, desktopInvoke, isDesktop } from "./desktop";

/** Folder watching exists only in the desktop app. */
export function canWatchFolders(): boolean {
  return isDesktop();
}

export function pickFiles(options: { accept?: string; multiple?: boolean } = {}): Promise<File[]> {
  return new Promise((resolve) => {
    const input = document.createElement("input");
    input.type = "file";
    if (options.accept) input.accept = options.accept;
    input.multiple = options.multiple ?? false;
    input.addEventListener("change", () => resolve(Array.from(input.files ?? [])), { once: true });
    input.addEventListener("cancel", () => resolve([]), { once: true });
    input.click();
  });
}

/** Save text the app made (a report) as a file. The PWA downloads it through a temporary link;
 * the desktop app asks where in a native save dialog. */
export function saveFile(name: string, content: string, type = "text/plain"): void {
  if (isDesktop()) {
    // Cancelling the dialog is fine; a refusal (too large, unwritable folder) has nowhere
    // better to go than the console: the report stays on screen.
    desktopInvoke<boolean>("save_file", { name, content }).catch((error) => console.warn(error));
    return;
  }
  const url = URL.createObjectURL(new Blob([content], { type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  // Revoke after the click has been handled, or some browsers cancel the download.
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// --- The watched folder (desktop app only) -------------------------------------------------

/** A Timeline export lying in the watched folder. */
export interface WatchedFile {
  name: string;
  size: number;
  modified_ms: number;
}

/** Shows the native folder dialog; watching starts when a folder is picked. */
export function chooseWatchFolder(): Promise<DesktopInfo> {
  return desktopInvoke<DesktopInfo>("watch_choose");
}

export function stopWatching(): Promise<DesktopInfo> {
  return desktopInvoke<DesktopInfo>("watch_stop");
}

/** The exports not yet imported or ignored, newest first. */
export function listWatched(): Promise<WatchedFile[]> {
  return desktopInvoke<WatchedFile[]>("watch_list");
}

/** Don't offer this version of the file again (imported, or ignored). */
export function markWatchedHandled(file: WatchedFile): Promise<void> {
  return desktopInvoke<void>("watch_handled", {
    entry: { name: file.name, size: file.size, modifiedMs: file.modified_ms },
  });
}

/** The most the wrapper returns per read (desktop/core/src/watch.rs MAX_READ). */
export const WATCH_READ_BYTES = 8 * 1024 * 1024;

function decodeBase64(text: string): Uint8Array<ArrayBuffer> {
  const binary = atob(text);
  const bytes = new Uint8Array(new ArrayBuffer(binary.length));
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

async function readRange(
  name: string,
  start: number,
  end: number,
): Promise<Uint8Array<ArrayBuffer>> {
  const out = new Uint8Array(new ArrayBuffer(Math.max(0, end - start)));
  let filled = 0;
  while (start + filled < end) {
    const length = Math.min(WATCH_READ_BYTES, end - start - filled);
    const part = decodeBase64(
      await desktopInvoke<string>("watch_read", { name, offset: start + filled, length }),
    );
    if (part.length === 0) throw new Error("The file got shorter while it was being read.");
    out.set(part, filled);
    filled += part.length;
  }
  return out;
}

/**
 * The watched file as the uploader reads it (`size`, `name`, `type`, `slice().arrayBuffer()`),
 * read from disk one server chunk at a time, so a large export is never held whole in the page.
 */
export function watchedBlob(file: WatchedFile): Blob & { name: string; type: string } {
  const slice = (start = 0, end = file.size) => {
    const from = Math.max(0, Math.min(start, file.size));
    const to = Math.max(from, Math.min(end, file.size));
    return {
      size: to - from,
      arrayBuffer: async () => (await readRange(file.name, from, to)).buffer,
    };
  };
  return {
    name: file.name,
    size: file.size,
    type: "application/json",
    slice,
  } as unknown as Blob & { name: string; type: string };
}
