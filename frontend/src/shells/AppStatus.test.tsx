import { QueryClient } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { RegisterSWOptions } from "vite-plugin-pwa/types";
import { App } from "../App";
import { listenForInstallPrompt } from "../platform/install";
import { resetUpdatesForTests, startServiceWorker } from "../platform/updates";
import { ME, stubFetch } from "../test/fetch";
import { preloadDesktopShell } from "../test/lazy";
import { setDesktopMedia } from "../test/media";

// Some tests switch to (or start on) the lazily loaded desktop shell.
preloadDesktopShell();

function renderApp() {
  window.history.pushState({}, "", "/app/");
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<App queryClient={client} />);
}

function setOnline(value: boolean) {
  vi.spyOn(navigator, "onLine", "get").mockReturnValue(value);
  act(() => {
    window.dispatchEvent(new Event(value ? "online" : "offline"));
  });
}

afterEach(() => vi.restoreAllMocks());

test("offline before the account loaded: a clear offline screen, then the app once back online", async () => {
  setDesktopMedia(false);
  vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    }),
  );
  renderApp();
  expect(await screen.findByRole("heading", { name: "You're offline" })).toBeInTheDocument();
  expect(screen.queryByText("Loading…")).not.toBeInTheDocument();
  stubFetch([{ path: "/api/v1/me", body: ME }]);
  setOnline(true);
  expect(await screen.findByRole("link", { name: "History" })).toBeInTheDocument();
});

test("losing the network while signed in keeps the app and says saving needs a connection", async () => {
  setDesktopMedia(false);
  stubFetch([{ path: "/api/v1/me", body: ME }]);
  renderApp();
  await screen.findByRole("link", { name: "History" });
  setOnline(false);
  expect(screen.getByText("Offline. Saving needs a connection.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "History" })).toBeInTheDocument();
  setOnline(true);
  expect(screen.queryByText("Offline. Saving needs a connection.")).not.toBeInTheDocument();
});

test("a new version found while the page is in use is offered, not forced", async () => {
  const reload = vi.fn();
  resetUpdatesForTests(reload);
  let options: RegisterSWOptions = {};
  const skipWaiting = vi.fn(async () => {});
  startServiceWorker((o) => {
    options = o;
    return skipWaiting;
  });
  setDesktopMedia(false);
  stubFetch([{ path: "/api/v1/me", body: ME }]);
  renderApp();
  await userEvent.click(await screen.findByRole("link", { name: "Trips" }));
  act(() => options.onNeedRefresh?.());
  expect(skipWaiting).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: "Reload" }));
  expect(skipWaiting).toHaveBeenCalledTimes(1);
  act(() => options.onNeedReload?.());
  expect(reload).toHaveBeenCalledTimes(1);
});

test("the desktop account menu offers installing when the browser allows it", async () => {
  // The mobile shell's Me page is covered in MobileShell.test.tsx.
  const stop = listenForInstallPrompt();
  setDesktopMedia(true);
  stubFetch([
    { path: "/api/v1/me", body: ME },
    { path: "/api/v1/preferences", body: {} },
  ]);
  renderApp();
  await userEvent.click(await screen.findByText("Synthetic Member"));
  expect(screen.queryByRole("button", { name: "Install app" })).not.toBeInTheDocument();
  const event = new Event("beforeinstallprompt", { cancelable: true });
  const prompt = vi.fn(async () => {});
  Object.assign(event, { prompt, userChoice: Promise.resolve({ outcome: "dismissed" }) });
  act(() => {
    window.dispatchEvent(event);
  });
  await userEvent.click(screen.getByRole("button", { name: "Install app" }));
  expect(prompt).toHaveBeenCalledTimes(1);
  stop();
});
