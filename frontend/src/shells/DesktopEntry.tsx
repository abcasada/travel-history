import { useEffect, useState } from "react";
import { type DesktopInfo, desktopInfo } from "../platform/desktop";
import { globalShortcutAvailable, setGlobalShortcut } from "../platform/shortcuts";

/**
 * The desktop app's own entry in the account menu and on the Me tab (D-470): its version, the
 * "show Travel" shortcut (off by default), and where notifications come from. Not shown in a
 * browser. The server is changed from the app's Travel menu, not here: a page can't choose
 * the server.
 */
export function DesktopEntry() {
  const available = globalShortcutAvailable();
  const [info, setInfo] = useState<DesktopInfo | null>(null);
  const [note, setNote] = useState("");

  useEffect(() => {
    if (!available) return;
    let live = true;
    desktopInfo()
      .then((value) => live && setInfo(value))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [available]);

  if (!info) return null;

  const toggle = async (enabled: boolean) => {
    setNote("");
    try {
      const next = await setGlobalShortcut(enabled);
      setInfo(next);
      if (enabled && !next.globalShortcut) {
        setNote(`Another program already uses ${next.globalShortcutKeys}.`);
      }
    } catch {
      setNote("Couldn't change the shortcut.");
    }
  };

  return (
    <div className="mb-1 px-2 py-1 text-sm" data-testid="desktop-entry">
      <p className="text-slate-600">Desktop app {info.version}</p>
      <label className="mt-1 flex items-center gap-2">
        <input
          type="checkbox"
          checked={info.globalShortcut}
          onChange={(e) => void toggle(e.target.checked)}
        />
        Show Travel with {info.globalShortcutKeys} from any app
      </label>
      <p className="mt-1 text-xs text-slate-600">
        Notifications from the server reach browsers and phones; this app notifies about new
        Timeline exports in its watched folder.
      </p>
      {note && (
        <p role="status" className="text-xs text-slate-600">
          {note}
        </p>
      )}
    </div>
  );
}
