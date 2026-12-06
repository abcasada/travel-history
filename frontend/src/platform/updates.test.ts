import type { RegisterSWOptions } from "vite-plugin-pwa/types";
import type { Mock } from "vitest";
import {
  applyUpdate,
  resetUpdatesForTests,
  startServiceWorker,
  updateState as state,
  UPDATE_CHECK_MS,
} from "./updates";

function fakeRegister() {
  const calls: { options: RegisterSWOptions | null; skip: Mock<() => Promise<void>> } = {
    options: null,
    skip: vi.fn(async () => {}),
  };
  const register = (options: RegisterSWOptions) => {
    calls.options = options;
    return calls.skip;
  };
  return { calls, register };
}

let reload: Mock<() => void>;

beforeEach(() => {
  reload = vi.fn();
  resetUpdatesForTests(reload);
});

test("a new version arriving before anyone touched the page is taken at once", () => {
  const { calls, register } = fakeRegister();
  startServiceWorker(register);
  calls.options?.onNeedRefresh?.();
  expect(calls.skip).toHaveBeenCalledTimes(1);
  calls.options?.onNeedReload?.();
  expect(reload).toHaveBeenCalledTimes(1);
  expect(state()).toBe("none");
});

test("after the person has used the page, the update waits for Reload", () => {
  const { calls, register } = fakeRegister();
  startServiceWorker(register);
  window.dispatchEvent(new KeyboardEvent("keydown", { key: "a" }));
  calls.options?.onNeedRefresh?.();
  expect(calls.skip).not.toHaveBeenCalled();
  expect(state()).toBe("ready");
  applyUpdate();
  expect(calls.skip).toHaveBeenCalledTimes(1);
  calls.options?.onNeedReload?.();
  expect(reload).toHaveBeenCalledTimes(1);
});

test("another tab taking the update doesn't reload a page in use; Reload then just reloads", () => {
  const { calls, register } = fakeRegister();
  startServiceWorker(register);
  window.dispatchEvent(new Event("pointerdown"));
  calls.options?.onNeedReload?.();
  expect(reload).not.toHaveBeenCalled();
  expect(state()).toBe("ready");
  applyUpdate();
  expect(calls.skip).not.toHaveBeenCalled();
  expect(reload).toHaveBeenCalledTimes(1);
});

test("a long-running page asks for a new version hourly and, at most every ten minutes, on return", () => {
  vi.useFakeTimers();
  const { calls, register } = fakeRegister();
  startServiceWorker(register);
  const update = vi.fn(async () => {});
  calls.options?.onRegisteredSW?.("/app/sw.js", { update } as unknown as ServiceWorkerRegistration);
  vi.advanceTimersByTime(UPDATE_CHECK_MS);
  expect(update).toHaveBeenCalledTimes(1);
  document.dispatchEvent(new Event("visibilitychange"));
  expect(update).toHaveBeenCalledTimes(1);
  vi.advanceTimersByTime(11 * 60 * 1000);
  document.dispatchEvent(new Event("visibilitychange"));
  expect(update).toHaveBeenCalledTimes(2);
});

test("a failed check (offline) is ignored", async () => {
  vi.useFakeTimers();
  const { calls, register } = fakeRegister();
  startServiceWorker(register);
  const update = vi.fn(async () => {
    throw new TypeError("Failed to fetch");
  });
  calls.options?.onRegisteredSW?.("/app/sw.js", { update } as unknown as ServiceWorkerRegistration);
  vi.advanceTimersByTime(UPDATE_CHECK_MS);
  await Promise.resolve();
  expect(update).toHaveBeenCalledTimes(1);
});
