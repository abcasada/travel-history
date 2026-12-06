import { act, render, renderHook, screen } from "@testing-library/react";
import { apiFetch } from "../api/client";
import { AppStatus } from "../shells/AppStatus";
import { makeRecheckDue, stubFetch } from "../test/fetch";
import { recheckHold, recheckRefused, resetRecheckForTests } from "./recheck";
import { changed, hasUnsavedInput, holdUnsaved, useUnsavedInput } from "./unsaved";

const flush = () => act(() => Promise.resolve());

function setUp() {
  const navigate = vi.fn();
  resetRecheckForTests(navigate);
  const inner = stubFetch([
    { path: "/api/v1/trips", body: [] },
    { method: "PATCH", path: "/api/v1/trips/1", body: {} },
  ]);
  return { navigate, inner };
}

test("the registry holds while any input is unsaved, and a release is idempotent", async () => {
  const a = holdUnsaved();
  const b = holdUnsaved();
  a();
  a();
  expect(hasUnsavedInput()).toBe(true);
  b();
  expect(hasUnsavedInput()).toBe(false);
});

test("useUnsavedInput holds while dirty and lets go when clean or unmounted", () => {
  const { rerender, unmount } = renderHook(({ dirty }) => useUnsavedInput(dirty), {
    initialProps: { dirty: false },
  });
  expect(hasUnsavedInput()).toBe(false);
  rerender({ dirty: true });
  expect(hasUnsavedInput()).toBe(true);
  rerender({ dirty: false });
  expect(hasUnsavedInput()).toBe(false);
  rerender({ dirty: true });
  unmount();
  expect(hasUnsavedInput()).toBe(false);
});

test("changed compares plain values", () => {
  expect(changed({ a: "x", b: null }, { a: "x", b: null })).toBe(false);
  expect(changed({ a: "x", b: { lon: 1 } }, { a: "x", b: null })).toBe(true);
});

test("a re-check on a read waits for unsaved input, then redirects once it is saved", async () => {
  const { navigate, inner } = setUp();
  const release = holdUnsaved();
  makeRecheckDue(inner);
  await expect(apiFetch("/api/v1/trips")).rejects.toMatchObject({ status: 401 });
  await expect(apiFetch("/api/v1/trips")).rejects.toMatchObject({ status: 401 });
  expect(navigate).not.toHaveBeenCalled();
  expect(recheckHold()).toBe("held");
  // Within the grace the save still lands (D-122) and doesn't end the hold.
  await apiFetch("/api/v1/trips/1", { method: "PATCH" });
  expect(recheckHold()).toBe("held");
  release();
  await flush();
  expect(navigate).toHaveBeenCalledTimes(1);
  expect(recheckHold()).toBe("none");
});

test("the loop guard still applies to a redirect that waited", async () => {
  const { navigate, inner } = setUp();
  window.sessionStorage.setItem("travel.recheckRedirectAt", String(Date.now() - 5_000));
  const release = holdUnsaved();
  makeRecheckDue(inner);
  await expect(apiFetch("/api/v1/trips")).rejects.toMatchObject({ status: 401 });
  release();
  await flush();
  expect(navigate).not.toHaveBeenCalled();
  expect(recheckRefused()).toBe(true);
  expect(recheckHold()).toBe("none");
});

test("a release with no re-check due redirects nowhere", async () => {
  const { navigate } = setUp();
  holdUnsaved()();
  await flush();
  expect(navigate).not.toHaveBeenCalled();
});

test("a save refused past the grace says the session ended; a save after signing in clears it", async () => {
  const { navigate, inner } = setUp();
  const release = holdUnsaved();
  makeRecheckDue(inner, { pastGrace: true });
  await expect(apiFetch("/api/v1/trips/1", { method: "PATCH" })).rejects.toMatchObject({
    status: 401,
  });
  expect(recheckHold()).toBe("ended");
  // A read refused afterwards doesn't downgrade it.
  await expect(apiFetch("/api/v1/trips")).rejects.toMatchObject({ status: 401 });
  expect(recheckHold()).toBe("ended");
  // Signed in again in another tab: the same cookie makes this tab's save work.
  vi.stubGlobal("fetch", inner);
  await apiFetch("/api/v1/trips/1", { method: "PATCH" });
  expect(recheckHold()).toBe("none");
  release();
  await flush();
  expect(navigate).not.toHaveBeenCalled();
});

test("a read answered while held means the session is fresh again", async () => {
  const { navigate, inner } = setUp();
  const release = holdUnsaved();
  makeRecheckDue(inner);
  await expect(apiFetch("/api/v1/trips")).rejects.toMatchObject({ status: 401 });
  vi.stubGlobal("fetch", inner);
  await apiFetch("/api/v1/trips");
  expect(recheckHold()).toBe("none");
  release();
  await flush();
  expect(navigate).not.toHaveBeenCalled();
});

test("other 401s are untouched by unsaved input", async () => {
  const { navigate } = setUp();
  holdUnsaved();
  stubFetch([{ path: "/api/v1/trips", status: 401, body: { detail: "authentication required" } }]);
  await expect(apiFetch("/api/v1/trips")).rejects.toMatchObject({ status: 401 });
  expect(recheckHold()).toBe("none");
  expect(navigate).not.toHaveBeenCalled();
});

test("the notice says what is happening and offers sign-in in a new tab", async () => {
  const { inner } = setUp();
  render(<AppStatus />);
  holdUnsaved();
  makeRecheckDue(inner);
  await act(() => apiFetch("/api/v1/trips").catch(() => {}));
  expect(screen.getByTestId("recheck-notice")).toHaveTextContent(
    "Save or discard your changes, and the app signs in again by itself.",
  );
  makeRecheckDue(inner, { pastGrace: true });
  await act(() => apiFetch("/api/v1/trips/1", { method: "PATCH" }).catch(() => {}));
  expect(screen.getByRole("alert")).toHaveTextContent("that change wasn't saved");
  const link = screen.getByRole("link", { name: "Sign in again in a new tab" });
  expect(link).toHaveAttribute("href", "/auth/login?next=%2Fapp%2F");
  expect(link).toHaveAttribute("target", "_blank");
});
