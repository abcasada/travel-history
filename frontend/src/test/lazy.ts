/** Load lazily imported components before a test file's timed waits (item 43f).
 *
 * The first import of a lazy() chunk in Vitest transforms its whole module graph (the desktop
 * shell pulls in the route editor, review queue, stats …). On a loaded machine that took longer
 * than a findBy's 1 s, and the test saw the Suspense fallback (an empty body). Importing the
 * chunks once in beforeAll moves that one-off cost out of every timed wait; lazy() then
 * resolves from the module cache in a microtask, as it does in the app once a chunk is cached. */
import { beforeAll } from "vitest";
import { loadRouteEditorLayer } from "../routing/LegRouteLayer";
import { loadRouteEditor } from "../routing/LegRoutePage";
import { loadDesktopShell } from "../shells/Shell";

// Bounds a load that finishes as soon as the modules are transformed, never a poll, so it can
// be generous: the default 10 s hook limit is close to the worst transform time seen under load.
const LOAD_LIMIT_MS = 60_000;

function preload(...loaders: (() => Promise<unknown>)[]) {
  beforeAll(async () => {
    await Promise.all(loaders.map((load) => load()));
  }, LOAD_LIMIT_MS);
}

/** For files that render the whole App on (or switch to) the desktop layout. */
export const preloadDesktopShell = () => preload(loadDesktopShell);

/** For files that open the route drag editor. */
export const preloadRouteEditor = () => preload(loadRouteEditor, loadRouteEditorLayer);
