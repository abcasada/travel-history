import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { vi } from "vitest";
import { AuthGate } from "../auth/AuthGate";
import { ME, type Route, stubFetch } from "../test/fetch";
import { UploadDevicesPage } from "./UploadDevices";

const SECRET = `upl_${"S".repeat(43)}`;
const QR = "data:image/svg+xml;base64,PHN2Zy8+";
const LINK = `com.adamcasada.travel:/pair?server=https%3A%2F%2Ftravel.example.test&token=${SECRET}`;

const PHONE = {
  id: 7,
  name: "Synthetic phone",
  scopes: ["photos", "trips_read"],
  token_prefix: "upl_AbCd",
  created_at: "2026-11-01T10:00:00Z",
  last_used_at: "2026-11-02T10:00:00Z",
  revoked_at: null,
};
const OLD = {
  ...PHONE,
  id: 3,
  name: "Old tablet",
  token_prefix: "upl_Zz9_",
  revoked_at: "2026-10-01T00:00:00Z",
};
const BEFORE_TRIPS = { ...PHONE, id: 5, name: "Paired early", scopes: ["photos"] };

function renderPage(routes: Route[], me = ME) {
  const fetchMock = stubFetch([{ path: "/api/v1/me", body: me }, ...routes]);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/devices"]}>
        <AuthGate>
          <UploadDevicesPage />
        </AuthGate>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return fetchMock;
}

test("lists devices by prefix with their last use, and revoke for live ones", async () => {
  renderPage([{ path: "/api/v1/upload-tokens", body: [PHONE, OLD] }]);
  expect(await screen.findByText("Synthetic phone")).toBeInTheDocument();
  expect(screen.getByText("upl_AbCd…")).toBeInTheDocument();
  expect(screen.getByText(/last used/)).toBeInTheDocument();
  expect(screen.getByText(/Revoked/)).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: "Revoke" })).toHaveLength(1);
});

test("each live device says what it can do; one paired before the trip list says to re-pair", async () => {
  renderPage([{ path: "/api/v1/upload-tokens", body: [PHONE, BEFORE_TRIPS, OLD] }]);
  expect(await screen.findByText(/list the trips you can add photos to/)).toBeInTheDocument();
  expect(screen.getByText(/add the device again for the trip list/)).toBeInTheDocument();
  // Revoked devices can do nothing, so they say nothing about it.
  expect(screen.getAllByText(/Can upload photos/)).toHaveLength(2);
});

test("a device never used says so", async () => {
  renderPage([{ path: "/api/v1/upload-tokens", body: [{ ...PHONE, last_used_at: null }] }]);
  expect(await screen.findByText(/last used never/)).toBeInTheDocument();
});

test("adding a device shows its token once with the pairing link and QR code", async () => {
  const user = userEvent.setup();
  const fetchMock = renderPage([
    { path: "/api/v1/upload-tokens", body: [] },
    {
      method: "POST",
      path: "/api/v1/upload-tokens",
      status: 201,
      body: {
        device: { ...PHONE, last_used_at: null },
        token: SECRET,
        server: "https://travel.example.test",
        pair_link: LINK,
        pair_qr: QR,
      },
    },
  ]);
  await user.type(await screen.findByLabelText("Name"), "Synthetic phone");
  await user.click(screen.getByRole("button", { name: "Create token" }));

  expect(await screen.findByLabelText("Token")).toHaveValue(SECRET);
  expect(screen.getByRole("link", { name: "Open in the companion app" })).toHaveAttribute(
    "href",
    LINK,
  );
  expect(screen.getByAltText("Pairing QR code")).toHaveAttribute("src", QR);
  expect(screen.getByText("https://travel.example.test")).toBeInTheDocument();
  expect(screen.getByText(/only time the token is shown/)).toBeInTheDocument();
  const post = fetchMock.mock.calls.find(([, init]) => init?.method === "POST");
  // Timeline uploads are opt-in (D-430).
  expect(JSON.parse(String(post?.[1]?.body))).toEqual({ name: "Synthetic phone", imports: false });

  await user.click(screen.getByRole("button", { name: /Done, hide the token/ }));
  expect(screen.queryByLabelText("Token")).not.toBeInTheDocument();
  expect(document.body.textContent).not.toContain(SECRET);
});

test("Timeline uploads are asked for only when ticked, and the device then says so", async () => {
  const user = userEvent.setup();
  const withImports = { ...PHONE, scopes: ["photos", "trips_read", "imports"] };
  const fetchMock = renderPage([
    { path: "/api/v1/upload-tokens", body: [withImports] },
    {
      method: "POST",
      path: "/api/v1/upload-tokens",
      status: 201,
      body: {
        device: withImports,
        token: SECRET,
        server: "https://x.test",
        pair_link: LINK,
        pair_qr: QR,
      },
    },
  ]);
  expect(await screen.findByText(/can upload Timeline exports/)).toBeInTheDocument();
  const box = screen.getByRole("checkbox", { name: /Also allow Timeline uploads/ });
  expect(box).not.toBeChecked();
  await user.type(screen.getByLabelText("Name"), "Synthetic phone");
  await user.click(box);
  await user.click(screen.getByRole("button", { name: "Create token" }));
  await screen.findByLabelText("Token");
  const post = fetchMock.mock.calls.find(([, init]) => init?.method === "POST");
  expect(JSON.parse(String(post?.[1]?.body))).toEqual({ name: "Synthetic phone", imports: true });
});

test("revoking asks first, then calls the API", async () => {
  const user = userEvent.setup();
  vi.stubGlobal(
    "confirm",
    vi.fn(() => true),
  );
  const fetchMock = renderPage([
    { path: "/api/v1/upload-tokens", body: [PHONE] },
    {
      method: "POST",
      path: "/api/v1/upload-tokens/7/revoke",
      body: { ...PHONE, revoked_at: "2026-11-03T00:00:00Z" },
    },
  ]);
  await user.click(await screen.findByRole("button", { name: "Revoke" }));
  expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining("photos still on their way"));
  await waitFor(() =>
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).endsWith("/api/v1/upload-tokens/7/revoke")),
    ).toBe(true),
  );
});

test("viewers can't add devices", async () => {
  renderPage([{ path: "/api/v1/upload-tokens", body: [] }], { ...ME, role: "viewer" });
  expect(await screen.findByText(/Viewers don't add photos/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Create token" })).not.toBeInTheDocument();
});
