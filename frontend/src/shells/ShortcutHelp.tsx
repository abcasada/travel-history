const ROWS: [string, string][] = [
  ["?", "Show or hide this help"],
  ["/", "Search trips"],
  ["g then m / t / r / s / v / h", "Go to Map, Trips, Review, Stats, Vehicles, History"],
  ["[ and ]", "Narrow or widen the list"],
  ["\\", "Hide or show the list"],
  ["j / k", "Trip list: next or previous trip"],
  ["Enter or o", "Open the trip under the cursor"],
  ["e", "Edit the trip under the cursor, or the open trip"],
  ["x", "Select or deselect the trip under the cursor"],
  ["Shift+J / Shift+K", "Extend the selection down or up"],
  ["* then a / n", "Select all listed trips, or none"],
  ["f", "Fit the map to the selected trips"],
  ["t / u / p", "Tag, purpose or people for the selected trips"],
  ["1 to 7", "Set that purpose on the selected trips"],
  ["j / k", "Review: next or previous suggestion (while splitting: move the split point)"],
  ["a", "Review: accept (confirms and locks the trip)"],
  ["Shift+A", "Review: add the suggestion to the trip of yours it overlaps"],
  ["r then r or Enter", "Review: reject (never suggested again)"],
  ["m / Shift+M", "Review: merge with the next or previous suggestion"],
  ["s then Enter or s", "Review: split after a leg (j / k choose the leg)"],
  ["o or Enter", "Review: open the suggestion's trip page"],
  ["t / u / 1 to 7", "Review: tag or set the purpose of the trips accepted here"],
  ["u / Shift+U", "Undo or redo in the route editor"],
  ["Esc", "Close dialogs, cancel, clear the selection"],
];

export function ShortcutHelp({ onClose }: { onClose: () => void }) {
  return (
    <div className="fixed inset-0 z-30 flex items-center justify-center bg-black/30">
      <div
        role="dialog"
        aria-label="Keyboard shortcuts"
        className="max-h-[90vh] w-[32rem] overflow-auto rounded-lg bg-white p-5 shadow-xl"
      >
        <h2 className="mb-3 text-lg font-semibold">Keyboard shortcuts</h2>
        <table className="w-full text-sm">
          <tbody>
            {ROWS.map(([keys, action]) => (
              <tr key={`${keys} ${action}`}>
                <td className="py-1 pr-4 font-mono">{keys}</td>
                <td className="py-1">{action}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <button type="button" className="mt-4 rounded bg-slate-100 px-3 py-1" onClick={onClose}>
          Close
        </button>
      </div>
    </div>
  );
}
