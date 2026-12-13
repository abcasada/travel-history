import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import type { MeOut } from "../api/generated";
import { ME, stubFetch } from "../test/fetch";
import { AuthGate } from "./AuthGate";

const NEW: MeOut = { ...ME, onboarding_done_at: null };
const DONE: MeOut = { ...ME, onboarding_done_at: "2026-12-12T10:00:00Z" };

function renderApp(me: MeOut) {
  const fetchMock = stubFetch([
    { path: "/api/v1/me", body: me },
    { method: "POST", path: "/api/v1/me/onboarding-done", body: DONE },
  ]);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/"]}>
        <AuthGate>
          <Routes>
            <Route path="/" element={<p>Home page</p>} />
            <Route path="/history" element={<p>History page</p>} />
            <Route path="/trackers" element={<p>Trackers page</p>} />
          </Routes>
        </AuthGate>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return fetchMock;
}

const finished = (fetchMock: ReturnType<typeof stubFetch>) =>
  fetchMock.mock.calls.some(
    ([url, init]) => init?.method === "POST" && String(url).endsWith("/me/onboarding-done"),
  );

test("a new account sees the welcome once, then the app", async () => {
  const fetchMock = renderApp(NEW);
  expect(
    await screen.findByRole("heading", { name: /Welcome, Synthetic Member/ }),
  ).toBeInTheDocument();
  expect(screen.getByText(/isn't linked to a person yet/)).toBeInTheDocument();
  expect(screen.queryByText("Home page")).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Start" }));
  expect(await screen.findByText("Home page")).toBeInTheDocument();
  await waitFor(() => expect(finished(fetchMock)).toBe(true));
});

test("the getting-started links finish the welcome and open their page", async () => {
  renderApp(NEW);
  await userEvent.click(await screen.findByRole("button", { name: "Import your Google Timeline" }));
  expect(await screen.findByText("History page")).toBeInTheDocument();
});

test("a linked account is told which person it is", async () => {
  renderApp({ ...NEW, person_id: 4, person_name: "Synthetic Cousin" });
  expect(await screen.findByText("Synthetic Cousin")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Set up live location tracking" })).toBeInTheDocument();
});

test("a Viewer gets no import or tracking links", async () => {
  renderApp({ ...NEW, role: "viewer" });
  expect(await screen.findByRole("button", { name: "Start" })).toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "Import your Google Timeline" }),
  ).not.toBeInTheDocument();
});

test("an onboarded account goes straight to the app", async () => {
  const fetchMock = renderApp(DONE);
  expect(await screen.findByText("Home page")).toBeInTheDocument();
  expect(finished(fetchMock)).toBe(false);
});
