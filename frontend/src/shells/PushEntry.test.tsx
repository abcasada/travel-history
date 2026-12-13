import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { AuthGate } from "../auth/AuthGate";
import { keyBytes, rememberAccount } from "../platform/notifications";
import { ME, stubFetch } from "../test/fetch";
import { PushEntry, PushSync } from "./PushEntry";

// A synthetic application server key: 65 bytes, an uncompressed point's shape.
const PUBLIC_KEY = `BA${"A".repeat(84)}`;
const ENDPOINT = "https://fcm.googleapis.com/fcm/send/SYNTHETIC";
const CONFIG = { available: true, public_key: PUBLIC_KEY, subscriptions: 0 };

class FakeSubscription {
  options = { applicationServerKey: keyBytes(PUBLIC_KEY).buffer };
  endpoint = ENDPOINT;
  unsubscribe = vi.fn(async () => {
    browser.subscription = null;
    return true;
  });
  toJSON() {
    return { endpoint: ENDPOINT, keys: { p256dh: "SYNTHETIC-p256dh", auth: "SYNTHETIC-auth" } };
  }
}

const browser: { subscription: FakeSubscription | null; permission: NotificationPermission } = {
  subscription: null,
  permission: "default",
};
const pushManager = {
  getSubscription: vi.fn(async () => browser.subscription),
  subscribe: vi.fn(async () => {
    browser.subscription = new FakeSubscription();
    return browser.subscription;
  }),
};
const requestPermission = vi.fn(async (): Promise<NotificationPermission> => {
  browser.permission = "granted";
  return browser.permission;
});

function installPush() {
  vi.stubGlobal("Notification", {
    get permission() {
      return browser.permission;
    },
    requestPermission,
  });
  vi.stubGlobal("PushManager", class {});
  Object.defineProperty(navigator, "serviceWorker", {
    configurable: true,
    value: { getRegistration: vi.fn(async () => ({ pushManager })) },
  });
}

function removePush() {
  // jsdom has no service worker; undo the stub.
  delete (navigator as { serviceWorker?: unknown }).serviceWorker;
}

beforeEach(() => {
  browser.subscription = null;
  browser.permission = "default";
  vi.clearAllMocks();
  window.localStorage.clear();
  installPush();
});
afterEach(() => {
  removePush();
  vi.unstubAllGlobals();
});

function renderEntry(config: unknown = CONFIG) {
  const fetchMock = stubFetch([
    { path: "/api/v1/me", body: ME },
    { path: "/api/v1/push/config", body: config },
    { method: "POST", path: "/api/v1/push/subscriptions", status: 201, body: { id: 1 } },
    { method: "DELETE", path: "/api/v1/push/subscriptions", status: 204 },
    { method: "POST", path: "/api/v1/push/test", status: 202 },
  ]);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <AuthGate>
        <PushEntry />
        <PushSync />
      </AuthGate>
    </QueryClientProvider>,
  );
  return fetchMock;
}

const writes = (fetchMock: ReturnType<typeof stubFetch>) =>
  fetchMock.mock.calls
    .filter(([, init]) => init?.method && init.method !== "GET")
    .map(([url, init]) => ({
      call: `${init?.method} ${new URL(String(url), "http://localhost").pathname}`,
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
    }));

test("turning notifications on asks for permission only on the click, then subscribes", async () => {
  const fetchMock = renderEntry();
  const button = await screen.findByRole("button", {
    name: "Turn on notifications on this device",
  });
  expect(requestPermission).not.toHaveBeenCalled();
  await userEvent.click(button);
  expect(await screen.findByText("Notifications are on for this device.")).toBeInTheDocument();
  expect(requestPermission).toHaveBeenCalledTimes(1);
  const [options] = pushManager.subscribe.mock.calls[0] as unknown as [PushSubscriptionOptionsInit];
  expect(options.userVisibleOnly).toBe(true);
  expect(Array.from(options.applicationServerKey as Uint8Array)).toEqual(
    Array.from(keyBytes(PUBLIC_KEY)),
  );
  expect(writes(fetchMock)).toEqual([
    {
      call: "POST /api/v1/push/subscriptions",
      body: { endpoint: ENDPOINT, keys: { p256dh: "SYNTHETIC-p256dh", auth: "SYNTHETIC-auth" } },
    },
  ]);
  expect(window.localStorage.getItem("travel.push.account")).toBe(String(ME.id));
});

test("turning them off unsubscribes the browser and tells the server", async () => {
  browser.subscription = new FakeSubscription();
  browser.permission = "granted";
  rememberAccount(ME.id);
  const fetchMock = renderEntry();
  await userEvent.click(await screen.findByRole("button", { name: "Turn off notifications" }));
  expect(
    await screen.findByRole("button", { name: "Turn on notifications on this device" }),
  ).toBeInTheDocument();
  expect(browser.subscription).toBeNull();
  expect(writes(fetchMock)).toContainEqual({
    call: "DELETE /api/v1/push/subscriptions",
    body: { endpoint: ENDPOINT },
  });
  expect(window.localStorage.getItem("travel.push.account")).toBeNull();
});

test("a test notification can be sent while on", async () => {
  browser.subscription = new FakeSubscription();
  browser.permission = "granted";
  rememberAccount(ME.id);
  const fetchMock = renderEntry();
  await userEvent.click(await screen.findByRole("button", { name: "Send a test notification" }));
  expect(await screen.findByText(/It should arrive in a few seconds/)).toBeInTheDocument();
  expect(writes(fetchMock).map((w) => w.call)).toContain("POST /api/v1/push/test");
});

test("a refused permission says so and subscribes nothing", async () => {
  requestPermission.mockImplementationOnce(async () => {
    browser.permission = "denied";
    return "denied";
  });
  const fetchMock = renderEntry();
  await userEvent.click(
    await screen.findByRole("button", { name: "Turn on notifications on this device" }),
  );
  expect(await screen.findByText(/blocked for this site/)).toBeInTheDocument();
  expect(pushManager.subscribe).not.toHaveBeenCalled();
  expect(writes(fetchMock)).toEqual([]);
});

test("nothing shows when the server can't send Web Push", async () => {
  const fetchMock = renderEntry({ available: false, public_key: null, subscriptions: 0 });
  await waitFor(() =>
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/push/config"))).toBe(true),
  );
  expect(screen.queryByTestId("push-entry")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /notifications/ })).not.toBeInTheDocument();
});

test("on an iPhone outside the home-screen app it says to install first", async () => {
  removePush();
  vi.stubGlobal("Notification", undefined);
  // Safari tabs on iOS have no Notification at all.
  delete (window as { Notification?: unknown }).Notification;
  const agent = vi.spyOn(navigator, "userAgent", "get");
  agent.mockReturnValue("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)");
  renderEntry();
  expect(await screen.findByText(/install the app first/)).toBeInTheDocument();
  agent.mockRestore();
});

test("another account's subscription on this browser shows as off and isn't re-sent", async () => {
  browser.subscription = new FakeSubscription();
  browser.permission = "granted";
  rememberAccount(ME.id + 1);
  const fetchMock = renderEntry();
  expect(
    await screen.findByRole("button", { name: "Turn on notifications on this device" }),
  ).toBeInTheDocument();
  expect(writes(fetchMock)).toEqual([]);
});

test("this account's own subscription is re-sent once at sign-in", async () => {
  browser.subscription = new FakeSubscription();
  browser.permission = "granted";
  rememberAccount(ME.id);
  const fetchMock = renderEntry();
  await waitFor(() =>
    expect(writes(fetchMock).map((w) => w.call)).toEqual(["POST /api/v1/push/subscriptions"]),
  );
});
