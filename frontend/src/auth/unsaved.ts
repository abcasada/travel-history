/**
 * Unsaved input, app-wide (D-131). Every editor with input that a page load would lose registers
 * here while it has some (`useUnsavedInput`); the hourly re-check (recheck.ts) consults the
 * registry before sending the tab to sign-in and waits until it empties (saved, discarded or
 * closed). One registry, not a copy per form: a form only says whether it is dirty.
 *
 * Nothing is stored: the input stays in the page's memory, so no draft can outlive the tab or a
 * sign-out on a shared device.
 */
import { useEffect } from "react";

const holds = new Set<object>();
const clearedListeners = new Set<() => void>();
let checkQueued = false;

/** Mark input as unsaved until the returned release is called (idempotent). */
export function holdUnsaved(): () => void {
  const token = {};
  holds.add(token);
  return () => {
    if (!holds.delete(token) || holds.size > 0 || checkQueued) return;
    // Wait for the rest of the render: a form that closes as another opens with input (or
    // StrictMode's effect replay) must not look like "nothing unsaved" for a moment.
    checkQueued = true;
    queueMicrotask(() => {
      checkQueued = false;
      if (holds.size === 0) for (const listener of [...clearedListeners]) listener();
    });
  };
}

export function hasUnsavedInput(): boolean {
  return holds.size > 0;
}

/** Called once the last unsaved input is saved or dropped. Returns an unsubscribe. */
export function onUnsavedCleared(listener: () => void): () => void {
  clearedListeners.add(listener);
  return () => clearedListeners.delete(listener);
}

/** Holds while `dirty` is true and the component is mounted. */
export function useUnsavedInput(dirty: boolean): void {
  useEffect(() => (dirty ? holdUnsaved() : undefined), [dirty]);
}

/** Whether form values differ from what was loaded or last saved (plain data only). */
export function changed<T>(values: T, baseline: T): boolean {
  return JSON.stringify(values) !== JSON.stringify(baseline);
}

/** Tests only: forget every hold (listeners stay: recheck.ts registers once at load). */
export function resetUnsavedForTests(): void {
  holds.clear();
}
