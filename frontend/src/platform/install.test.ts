import { act, renderHook } from "@testing-library/react";
import { setStandaloneMedia } from "../test/media";
import { isIos, listenForInstallPrompt, promptInstall, useInstallMethod } from "./install";

function fakePromptEvent(outcome: "accepted" | "dismissed") {
  const event = new Event("beforeinstallprompt", { cancelable: true });
  const prompt = vi.fn(async () => {});
  Object.assign(event, { prompt, userChoice: Promise.resolve({ outcome }) });
  return { event, prompt };
}

let stop: () => void;
beforeEach(() => {
  stop = listenForInstallPrompt();
});
afterEach(() => stop());

test("without a prompt event a desktop browser can't offer installing", () => {
  const { result } = renderHook(useInstallMethod);
  expect(result.current).toBe("unsupported");
});

test("the held prompt is offered, shown once on request, and the browser's own bar suppressed", async () => {
  const { result } = renderHook(useInstallMethod);
  const { event, prompt } = fakePromptEvent("accepted");
  act(() => {
    window.dispatchEvent(event);
  });
  expect(event.defaultPrevented).toBe(true);
  expect(result.current).toBe("prompt");
  let accepted = false;
  await act(async () => {
    accepted = await promptInstall();
  });
  expect(accepted).toBe(true);
  expect(prompt).toHaveBeenCalledTimes(1);
  expect(result.current).toBe("unsupported");
  expect(await promptInstall()).toBe(false);
  act(() => {
    window.dispatchEvent(new Event("appinstalled"));
  });
  expect(result.current).toBe("installed");
});

test("running installed (standalone) needs no install entry", () => {
  setStandaloneMedia(true);
  const { result } = renderHook(useInstallMethod);
  expect(result.current).toBe("installed");
});

test("iPhones and iPads (which call themselves Macs) are recognised", () => {
  const nav = (userAgent: string, platform = "", maxTouchPoints = 0) =>
    ({ userAgent, platform, maxTouchPoints }) as Navigator;
  expect(isIos(nav("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)"))).toBe(true);
  expect(isIos(nav("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", "MacIntel", 5))).toBe(true);
  expect(isIos(nav("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", "MacIntel", 0))).toBe(false);
  expect(isIos(nav("Mozilla/5.0 (Linux; Android 15)", "Linux armv8l", 5))).toBe(false);
});
