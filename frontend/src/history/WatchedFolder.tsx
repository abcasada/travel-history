import { useCallback, useEffect, useState } from "react";
import { type DesktopInfo, desktopInfo } from "../platform/desktop";
import {
  canWatchFolders,
  chooseWatchFolder,
  listWatched,
  markWatchedHandled,
  stopWatching,
  type WatchedFile,
  watchedBlob,
} from "../platform/files";

/** How often the page asks the desktop app for new exports while it is open. */
export const WATCH_REFRESH_MS = 10_000;

function size(bytes: number) {
  return bytes >= 1e6
    ? `${(bytes / 1e6).toFixed(1)} MB`
    : `${Math.max(1, Math.round(bytes / 1e3))} kB`;
}

/**
 * The desktop app's watched folder on Raw history (D-470): off until the person picks a folder;
 * then new Timeline exports in it are listed here (and announced by a notification) with
 * Import and Ignore. Nothing is uploaded without a click. Not shown in a browser.
 */
export function WatchedFolder({
  busy,
  onImport,
}: {
  busy: boolean;
  onImport: (file: Blob & { name: string; type: string }) => Promise<boolean>;
}) {
  const desktop = canWatchFolders();
  const [info, setInfo] = useState<DesktopInfo | null>(null);
  const [files, setFiles] = useState<WatchedFile[]>([]);
  const [note, setNote] = useState("");

  const refresh = useCallback(async () => {
    try {
      setFiles(await listWatched());
    } catch {
      setFiles([]);
    }
  }, []);

  useEffect(() => {
    if (!desktop) return;
    let live = true;
    desktopInfo()
      .then((value) => live && setInfo(value))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [desktop]);

  const watching = info?.watchFolder ?? null;
  useEffect(() => {
    if (!watching) {
      setFiles([]);
      return;
    }
    void refresh();
    const timer = window.setInterval(() => void refresh(), WATCH_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [watching, refresh]);

  if (!desktop || !info) return null;

  const act = async (work: () => Promise<DesktopInfo | undefined>) => {
    setNote("");
    try {
      const next = await work();
      if (next) setInfo(next);
    } catch (error) {
      setNote(error instanceof Error ? error.message : "That didn't work.");
    }
  };

  const importFile = (file: WatchedFile) =>
    act(async () => {
      if (await onImport(watchedBlob(file))) await markWatchedHandled(file);
      await refresh();
      return undefined;
    });

  const ignore = (file: WatchedFile) =>
    act(async () => {
      await markWatchedHandled(file);
      await refresh();
      return undefined;
    });

  return (
    <section className="mt-4 rounded border p-3 text-sm" data-testid="watched-folder">
      <h4 className="mb-1 font-medium">Watched folder</h4>
      {watching ? (
        <p className="mb-2 text-slate-600">
          Watching “{watching}” for new Timeline exports (.json files). New ones are listed here and
          announced with a notification; nothing is imported until you choose Import.
        </p>
      ) : (
        <p className="mb-2 text-slate-600">
          This desktop app can watch a folder, such as the one your exports are saved to, and offer
          each new Timeline export here. Off until you pick a folder.
        </p>
      )}
      <div className="flex gap-2">
        <button
          type="button"
          className="rounded-md border px-3 py-1"
          onClick={() => void act(chooseWatchFolder)}
        >
          {watching ? "Change folder…" : "Watch a folder…"}
        </button>
        {watching && (
          <button
            type="button"
            className="rounded-md border px-3 py-1"
            onClick={() => void act(stopWatching)}
          >
            Stop watching
          </button>
        )}
      </div>
      {files.length > 0 && (
        <ul className="mt-3 space-y-2">
          {files.map((file) => (
            <li
              key={`${file.name}|${file.size}|${file.modified_ms}`}
              className="flex flex-wrap items-center gap-2"
            >
              <span className="font-medium">{file.name}</span>
              <span className="text-slate-500">
                {size(file.size)} · {new Date(file.modified_ms).toLocaleString()}
              </span>
              <button
                type="button"
                className="rounded-md bg-blue-700 px-2 py-1 text-white disabled:opacity-50"
                disabled={busy}
                onClick={() => void importFile(file)}
              >
                Import
              </button>
              <button
                type="button"
                className="rounded-md border px-2 py-1"
                onClick={() => void ignore(file)}
              >
                Ignore
              </button>
            </li>
          ))}
        </ul>
      )}
      {note && (
        <p role="status" className="mt-2 text-red-700">
          {note}
        </p>
      )}
    </section>
  );
}
