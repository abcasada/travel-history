// Browser smoke test (dev stack only: signs in at the mock OIDC provider as dev-member).
// Run with ./dev e2e [base-url]; screenshots land in e2e/out/.
import { chromium } from "playwright-core";
import { firstLogin } from "./firstlogin.mjs";
const base = process.argv[2];
// Ports come from ./dev e2e (a worktree lane has its own block, D-98).
const cdpPort = process.env.CDP_PORT || "9222";
const oidcPort = process.env.OIDC_PORT || "8781";
const browser = await chromium.connectOverCDP(`http://127.0.0.1:${cdpPort}`);
const context = await browser.newContext({ viewport: { width: 1400, height: 850 } });
const page = await context.newPage();
const log = [];
let historyTilesMs; // reported in the final line, to spot slow runs (item 43f)
// Poll a condition the page can't signal with a locator (responses seen, counts), up to `ms`.
const until = async (condition, ms, describe) => {
  const deadline = Date.now() + ms;
  while (!condition()) {
    if (Date.now() > deadline) throw new Error(`timed out after ${ms} ms waiting for ${describe()}`);
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
};
// An upstream gap, not ours: OpenFreeMap's Noto Sans stacks have no glyphs for U+10400-U+104FF
// (Deseret, Osage), which some OSM place names in the basemap use; MapLibre draws those labels
// without them. Only this exact URL is ignored (checked 2026-11-24: neighbouring ranges are 200).
const glyphGap = "https://tiles.openfreemap.org/fonts/Noto%20Sans%20Regular/66560-66815.pbf";
page.on("console", (m) => { if (m.type() === "error" && m.location().url !== glyphGap) log.push(m.text()); });
// Name the URL of any 404, since the console line alone doesn't say which request failed.
page.on("response", (r) => { if (r.status() === 404 && r.url() !== glyphGap) log.push(`404 ${new URL(r.url()).pathname}`); });
// And of a request that got no answer at all (the console line doesn't name it either).
page.on("requestfailed", (r) => {
  const reason = r.failure()?.errorText ?? "";
  if (reason !== "net::ERR_ABORTED") log.push(`${reason} ${r.url().slice(0, 120)}`);
});
try {
await page.goto(`${base}/app/`);
// Production redirects straight to the provider (login wall); the dev server shows the SPA's link.
await page.waitForLoadState("networkidle");
if (!page.url().includes(`:${oidcPort}`)) await page.getByRole("link", { name: "Sign in" }).click();
await page.waitForURL((u) => u.port === oidcPort);
await page.locator("input[name=username]").fill("dev-member");
await page.locator("input[type=submit]").click();
await page.waitForURL(/\/app\//);
await firstLogin(page);
// Headless Chrome has no precise pointer, so the automatic choice is mobile; use the manual
// switch on the mobile shell's Me tab (D-150).
await page.getByRole("navigation", { name: "Tabs" }).getByRole("link", { name: "Me" }).click();
await page.getByLabel("Layout").selectOption("desktop");
await page.getByRole("link", { name: "Review" }).waitFor();
// Back to the map home from the Me page (now in the desktop shell).
await page.getByRole("link", { name: "Map", exact: true }).click();
try {
  await page.locator("canvas.maplibregl-canvas").waitFor({ timeout: 20000 });
} catch (e) {
  await page.screenshot({ path: "out/failure.png" });
  console.log(JSON.stringify({ url: page.url(), consoleErrors: log, body: (await page.locator("body").innerText()).slice(0, 500) }));
  throw e;
}
await page.waitForTimeout(4000);
await page.screenshot({ path: "out/desktop.png" });
await page.keyboard.press("?");
await page.getByRole("dialog", { name: "Keyboard shortcuts" }).waitFor();
await page.keyboard.press("Escape");
// The catalog (work-order item 20): create a trip, add yourself, two stops (typed coordinates
// and a map pick) and a leg between them, view it, edit its title, then delete it.
const tripRequests = [];
page.on("response", (r) => {
  const path = new URL(r.url()).pathname;
  if (/^\/api\/v1\/(trips|legs|stops|persons|me\/person|routing)/.test(path)) tripRequests.push([r.request().method(), path, r.status()]);
});
// A tiny synthetic picture (96x64 PNG, a gradient with a red corner; no metadata, no location).
const SYNTHETIC_PNG =
  "iVBORw0KGgoAAAANSUhEUgAAAGAAAABACAIAAABqVuVZAAAAkUlEQVR42u3RsQkAIRBFQUVtw0iutKv6QtsQrgMjA5V5BXzY2fjVGlb09B5uLK8aSikBmlVKATQdyhkQIECAAAECBAgQIECAAAFac9fb2l7SuwHd+nlAgAABAgRIgAABAgQIECBAgAQIECBAgAABAiRAgAABAgQIECABAgQIECBAgAABEiBAgAABOq44xqAw6QftdwqGrJVs8gAAAABJRU5ErkJggg==";
const syntheticPhoto = (name) => ({ name, mimeType: "image/png", buffer: Buffer.from(SYNTHETIC_PNG, "base64") });
// The thumbnail came back from the worker and the browser decoded it (served as WebP).
async function thumbnailLoaded(p, region) {
  const thumb = region.getByRole("list", { name: "Trip photos" }).getByRole("img").first();
  await thumb.waitFor({ timeout: 60000 });
  await p.waitForFunction((img) => img.complete && img.naturalWidth > 0, await thumb.elementHandle(), { timeout: 30000 });
  const src = await thumb.getAttribute("src");
  if (!/^\/api\/v1\/media\/\d+\/thumb$/.test(src)) throw new Error(`unexpected thumbnail src ${src}`);
}
const title = `E2E trip ${Date.now()}`;
await page.getByRole("link", { name: "Trips" }).click();
await page.getByRole("link", { name: "New trip" }).click();
await page.getByRole("heading", { name: "New trip" }).waitFor();
await page.getByLabel("Title", { exact: true }).fill(title);
await page.getByLabel("Start date").fill("2024-05-01");
await page.getByLabel("End date").fill("2024-05-03");
await page.getByRole("button", { name: "Create trip" }).click();
await page.waitForURL(/\/app\/trips\/\d+\/edit$/);
const tripId = Number(page.url().match(/trips\/(\d+)\/edit/)[1]);
await page.getByRole("button", { name: "Add me" }).click();
await page.getByRole("button", { name: "Remove Dev Member" }).waitFor();
await page.getByRole("button", { name: "Add stop" }).click();
await page.getByLabel("Place name").fill("E2E Start");
await page.getByLabel("Coordinates for the new stop").fill("37.6922, -97.3375");
await page.getByRole("button", { name: "Use", exact: true }).click();
await page.getByRole("form", { name: "New stop" }).getByRole("button", { name: "Add stop" }).click();
await page.getByText("E2E Start", { exact: true }).waitFor();
await page.getByRole("button", { name: "Add stop" }).click();
await page.getByLabel("Place name").fill("E2E End");
await page.getByRole("button", { name: "Pick on map" }).click();
await page.getByText(/Click the map to place/).waitFor();
const canvas = await page.locator("canvas.maplibregl-canvas").boundingBox();
await page.mouse.click(canvas.x + canvas.width * 0.6, canvas.y + canvas.height * 0.4);
await page.getByTestId("place-point").filter({ hasText: /\d+\.\d+, -?\d+\.\d+/ }).waitFor();
await page.getByRole("form", { name: "New stop" }).getByRole("button", { name: "Add stop" }).click();
await page.getByText("E2E End", { exact: true }).waitFor();
// A third stop in Kansas, found by city name in the GeoNames gazetteer (item 14; needs
// `./dev manage load_gazetteer`), so the leg can be routed below. The city names the stop.
await page.getByRole("button", { name: "Add stop" }).click();
await page.getByLabel("City for the new stop").fill("Salina, KS");
await page.getByRole("button", { name: /^Salina, Kansas, United States/ }).click();
if ((await page.getByLabel("Place name").inputValue()) !== "Salina, KS") throw new Error("city did not name the stop");
// Renamed so ./dev e2e's cleanup recognises the place it leaves behind (names starting "E2E ").
await page.getByLabel("Place name").fill("E2E Salina, KS");
await page.getByTestId("place-point").filter({ hasText: /^38\.8\d+, -97\.6\d+$/ }).waitFor();
await page.getByRole("form", { name: "New stop" }).getByRole("button", { name: "Add stop" }).click();
await page.getByText("E2E Salina, KS", { exact: true }).waitFor();
// A fourth stop by typed coordinates and no name: the server names it offline from its own
// boundaries and gazetteer (item 14a-2, D-170; needs `./dev load-reference`).
await page.getByRole("button", { name: "Add stop" }).click();
await page.getByLabel("Coordinates for the new stop").fill("38.80, -97.55");
await page.getByRole("button", { name: "Use", exact: true }).click();
const suggested = page.getByLabel("Place name");
await page.waitForFunction((el) => el.value.startsWith("near "), await suggested.elementHandle());
const nearName = await suggested.inputValue();
if (!/^near Salina, Kansas, United States$/.test(nearName)) throw new Error(`unexpected suggested name: ${nearName}`);
await suggested.fill("E2E near Salina"); // as above: the cleanup finds it by name
await page.getByRole("form", { name: "New stop" }).getByRole("button", { name: "Add stop" }).click();
await page.getByText("E2E near Salina", { exact: true }).waitFor();
await page.getByRole("button", { name: "Add leg" }).click();
await page.getByLabel("From stop").selectOption({ label: "E2E Start" });
await page.getByLabel("To stop").selectOption({ label: "E2E Salina, KS" });
await page.getByRole("form", { name: "New leg" }).getByRole("button", { name: "Add leg" }).click();
await page.getByText(/Drive\s+E2E Start\s+→\s+E2E Salina, KS/).first().waitFor();
// Who was on the first leg: the editor's per-leg people (Dev Member stays on it).
await page.getByRole("button", { name: /^People on Drive E2E Start/ }).click();
await page.getByRole("group", { name: "People on this leg" }).getByLabel("Dev Member").waitFor();
await page.getByRole("link", { name: "Done" }).click();
await page.waitForURL(new RegExp(`/app/trips/${tripId}$`));
await page.getByRole("heading", { name: title }).waitFor();
await page.getByRole("region", { name: "Who went" }).getByText("Dev Member").waitFor();
await page.getByRole("region", { name: "Itinerary" }).getByText(/E2E Start → E2E Salina, KS/).waitFor();
// The rest of the trip page (item 21b): a tag added by a new name, a note
// written and edited, the owner's own leg switch and public-consent switch.
const itinerary = page.getByRole("region", { name: "Itinerary" });
const tripTag = `e2e-21b-${Date.now()}`;
await page.getByLabel("Tag name").fill(tripTag);
await page.getByRole("button", { name: "Tag", exact: true }).click();
await page.getByRole("region", { name: "Tags" }).getByText(`#${tripTag}`).waitFor();
const notes = page.getByRole("region", { name: "Notes" });
await notes.getByRole("button", { name: "Add note" }).click();
await notes.getByLabel("Note", { exact: true }).fill("E2E note");
await notes.getByRole("form", { name: "New note" }).getByRole("button", { name: "Add note" }).click();
await notes.getByText("E2E note", { exact: true }).waitFor();
await notes.getByRole("button", { name: "Edit note by Dev Member" }).click();
await notes.getByLabel("Note", { exact: true }).fill("E2E note (edited)");
await notes.getByRole("button", { name: "Save note" }).click();
await notes.getByText("E2E note (edited)", { exact: true }).waitFor();
const answered = (part) => page.waitForResponse((r) => r.url().includes(part) && r.ok());
// Basic photos (item 31): upload a synthetic picture; the worker re-encodes it and the page shows
// its thumbnail, served by the permission-checked endpoint; the owner makes it the cover.
const photos = page.getByRole("region", { name: "Photos" });
await photos.getByTestId("photo-input").setInputFiles(syntheticPhoto("e2e-desktop.png"));
await thumbnailLoaded(page, photos);
await photos.getByRole("button", { name: "Open photo by Dev Member" }).click();
const viewer = page.getByRole("dialog", { name: "Photo" });
await Promise.all([answered("/cover"), viewer.getByRole("button", { name: "Make cover" }).click()]);
await viewer.getByRole("button", { name: "Remove as cover" }).waitFor();
await viewer.getByRole("button", { name: "Close photo" }).click();
await photos.getByText("Cover", { exact: true }).waitFor();
const onLeg = itinerary.getByLabel(/^I was on Drive E2E Start/);
// Controlled checkboxes: they flip once the server answered and the trip is reloaded, so click
// (check() would see the old state) and then wait for the new one.
const consent = page.getByLabel("Dev Member may appear on public pages");
await Promise.all([answered("/my-participation"), onLeg.click()]);
await page.waitForFunction((el) => !el.checked, await onLeg.elementHandle());
await Promise.all([answered("/my-participation"), onLeg.click()]);
await page.waitForFunction((el) => el.checked, await onLeg.elementHandle());
await Promise.all([answered("/consent"), consent.click()]);
await page.waitForFunction((el) => el.checked, await consent.elementHandle());
await page.waitForTimeout(2000);
await page.screenshot({ path: "out/trip-detail.png" });
// Routing (work-order item 25): propose a road route for the Kansas leg through the routing
// proxy, which must answer from the self-hosted Valhalla; save it as the leg's first version.
await page.getByRole("region", { name: "Itinerary" }).getByRole("link", { name: "Route" }).first().click();
await page.getByRole("button", { name: "Propose a route" }).click();
await page.getByText(/^Proposed: \d+\.\d km/).waitFor({ timeout: 30000 });
await page.getByText(/^By Valhalla \(self-hosted\)/).waitFor();
await page.getByTestId("route-attribution").getByText(/OpenStreetMap/).waitFor();
await page.waitForTimeout(1500);
await page.screenshot({ path: "out/route-proposal.png" });
await page.getByLabel("Note for this version").fill("E2E proposal");
await page.getByRole("button", { name: "Save as a new version" }).click();
await page.getByText(/Version 1 · routed · \d+\.\d km \(current\)/).waitFor();
await page.getByText(/Valhalla \(self-hosted\) [\d.]+.*OpenStreetMap/).waitFor();
// The drag editor (work-order item 26): drag the start anchor of the saved route a little, so
// the span to the next anchor is routed again through the proxy, and save a hand-edited version.
await page.getByRole("button", { name: "Reshape on the map" }).click();
await page.getByTestId("editor-status").getByText(/\d+ points, \d+ fixed/).waitFor();
await page.waitForTimeout(1500);
const box = await page.locator("canvas.maplibregl-canvas").boundingBox();
const [ax, ay] = (await page.evaluate(() => window.__routeEditorAnchors()))[0];
const routesBefore = tripRequests.filter(([m, path]) => m === "POST" && path === "/api/v1/routing/route").length;
await page.mouse.move(box.x + ax, box.y + ay);
await page.mouse.down();
for (let step = 1; step <= 10; step++) await page.mouse.move(box.x + ax + step * 4, box.y + ay + step * 3);
await page.mouse.up();
await page.getByRole("button", { name: "Undo" }).and(page.locator(":enabled")).waitFor({ timeout: 30000 });
const routesAfter = tripRequests.filter(([m, path]) => m === "POST" && path === "/api/v1/routing/route").length;
if (routesAfter !== routesBefore + 1) throw new Error(`editor routed ${routesAfter - routesBefore} times`);
await page.screenshot({ path: "out/route-editor.png" });
// Item 27: a click on an anchor opens its popup (Escape closes it without editing).
await page.waitForTimeout(500);
const [px, py] = (await page.evaluate(() => window.__routeEditorAnchors()))[0];
await page.mouse.click(box.x + px, box.y + py);
await page.getByTestId("route-editor-popup").getByText("Fixed point").waitFor();
await page.getByRole("button", { name: "Remove this point" }).waitFor();
await page.keyboard.press("Escape");
await page.getByTestId("route-editor-popup").waitFor({ state: "detached" });
await page.getByLabel("Note for this version").fill("E2E drag");
await page.getByRole("button", { name: "Save the edited route" }).click();
await page.getByText(/Version 2 · hand_edited · \d+\.\d km \(current\)/).waitFor();
// The version list says what the hand-edited version is made of (Route.sources).
await page.getByTestId("route-sources").filter({ hasText: /Valhalla \(self-hosted\) route, [\d,]+ points, checked/ }).first().waitFor();
await page.getByRole("link", { name: /Back to the trip/ }).click();
await page.getByRole("heading", { name: title }).waitFor();
await page.getByRole("link", { name: "Edit" }).click();
await page.getByRole("heading", { name: "Edit trip" }).waitFor();
await page.getByLabel("Title", { exact: true }).fill(`${title} (edited)`);
await page.getByRole("button", { name: "Save", exact: true }).click();
await page.getByText(/^Saved at /).waitFor();
// Vehicles (item 23): add a vehicle on /vehicles (after asking "Is it this one?"), pick it on the
// routed Kansas leg, see its distance in the statistics and open it from there; the vehicle is
// deleted once the trip is gone.
const carName = `E2E car ${Date.now()}`;
await page.goto(`${base}/app/vehicles`);
await page.getByRole("heading", { name: "Vehicles" }).waitFor();
await page.getByRole("link", { name: "Add vehicle" }).click();
await page.getByRole("heading", { name: "New vehicle" }).waitFor();
await page.getByLabel("Nickname", { exact: true }).fill(carName);
await page.getByLabel("Make", { exact: true }).fill("Synthetic");
await page.getByRole("button", { name: "Check" }).click();
// A run that stopped midway may have left an "E2E car": then it is listed as a candidate.
await page.getByText("No vehicle like it yet.").or(page.getByText(/^Is it this one\?/).first()).first().waitFor();
await page.getByLabel("Owned by").selectOption({ label: "Dev Member (me)" });
await page.getByRole("button", { name: "Add vehicle" }).click();
await page.getByRole("heading", { name: carName }).waitFor();
const vehicleUrl = page.url();
await page.getByRole("list", { name: "Ownership history" }).getByText("Dev Member").waitFor();
await page.goto(`${base}/app/trips/${tripId}/edit`);
await page.getByRole("heading", { name: "Edit trip" }).waitFor();
const legsSection = page.getByRole("region", { name: "Legs" });
await legsSection.getByRole("button", { name: "Edit", exact: true }).first().click();
await page.getByRole("form", { name: "Edit leg" }).getByLabel("Vehicle").selectOption({ label: carName });
await page.getByRole("form", { name: "Edit leg" }).getByRole("button", { name: "Save leg" }).click();
await page.getByRole("form", { name: "Edit leg" }).waitFor({ state: "detached" });
// A flight leg (item 21b), added after the drag editor (a wider map would change its anchors): airports and an airline from the reference data (OurAirports and
// OpenFlights, loaded by ./dev load-reference), a seat and a cabin.
await page.getByRole("button", { name: "Add leg" }).click();
const flightForm = page.getByRole("form", { name: "New leg" });
await flightForm.getByLabel("Mode").selectOption("flight");
// A new leg starts at the last one's stop; this one starts at the airport instead.
await flightForm.getByLabel("From stop").selectOption({ label: "No stop" });
await flightForm.getByLabel("From airport").fill("MCI");
await flightForm.getByRole("button", { name: /^MCI / }).first().click();
await flightForm.getByLabel("To airport").fill("DEN");
await flightForm.getByRole("button", { name: /^DEN / }).first().click();
await flightForm.getByLabel("Airline").fill("United Airlines");
await flightForm.getByRole("button", { name: /^UA United Airlines/ }).first().click();
await flightForm.getByLabel("Flight number", { exact: true }).fill("1234");
await flightForm.getByLabel("Seat", { exact: true }).fill("12A");
await flightForm.getByLabel("Cabin", { exact: true }).selectOption("economy");
await flightForm.getByRole("button", { name: "Add leg" }).click();
await page.getByText(/Flight\s+MCI .*→\s+DEN/).first().waitFor();
await page.getByRole("link", { name: "Done" }).click();
await page.getByRole("heading", { name: `${title} (edited)` }).waitFor();
await page.getByRole("region", { name: "Itinerary" }).getByText(/MCI → DEN · UA 1234 · seat 12A · Economy/).waitFor();
// Item 11: the flight leg got a frozen great-circle route, and the map draws it from that
// route (`routed`), not the dashed straight placeholder. MCI-DEN is short enough that the map's
// simplified copy keeps only a few of the 128 points.
{
  const tripId = Number(new URL(page.url()).pathname.split("/").at(-1));
  const get = async (path) => {
    const r = await page.request.get(`${base}${path}`);
    if (!r.ok()) throw new Error(`GET ${path}: ${r.status()}`);
    return r.json();
  };
  const flightLeg = (await get(`/api/v1/trips/${tripId}/legs`)).find((l) => l.mode === "flight");
  const route = await get(`/api/v1/routes/${flightLeg?.current_route_id}`);
  if (route.kind !== "great_circle") throw new Error(`flight route kind ${route.kind}`);
  const mapLeg = (await get("/api/v1/trips/map")).legs.find((l) => l.id === flightLeg.id);
  if (!mapLeg?.routed || mapLeg.coordinates.length < 2) throw new Error("no flight arc on the map");
  await page.screenshot({ path: "out/flight-arc.png" });
}
await page.getByRole("region", { name: "Itinerary" }).getByRole("link", { name: carName }).waitFor();
const tripPageUrl = page.url();
await page.getByRole("link", { name: "Stats", exact: true }).click();
const byVehicle = page.getByRole("region", { name: "Distances" }).getByRole("list", { name: "By vehicle" });
await byVehicle.getByRole("link", { name: carName }).click({ timeout: 20000 });
await page.getByRole("heading", { name: carName }).waitFor();
await page.screenshot({ path: "out/vehicle.png" });
await page.goto(tripPageUrl);
await page.getByRole("heading", { name: `${title} (edited)` }).waitFor();
page.once("dialog", (dialog) => dialog.accept());
await page.getByRole("button", { name: "Delete", exact: true }).click();
await page.waitForURL(/\/app\/trips$/);
// No leg uses the vehicle any more, so it can go too.
await page.goto(vehicleUrl);
await page.getByRole("heading", { name: carName }).waitFor();
page.once("dialog", (dialog) => dialog.accept());
await page.getByRole("button", { name: "Delete", exact: true }).click();
await page.waitForURL(/\/app\/vehicles$/);
await page.getByRole("link", { name: carName }).waitFor({ state: "detached" });
// The trip took its tag along; the tag itself is renamed on /tags (item 21b), then deleted.
await page.goto(`${base}/app/tags`);
await page.getByRole("heading", { name: "My tags" }).waitFor();
await page.getByRole("button", { name: `Edit #${tripTag}` }).click();
await page.getByRole("form", { name: `Edit tag ${tripTag}` }).getByLabel("Colour").fill("#16a34a");
await page.getByRole("form", { name: `Edit tag ${tripTag}` }).getByRole("button", { name: "Save" }).click();
page.once("dialog", (dialog) => dialog.accept());
await page.getByRole("button", { name: `Delete #${tripTag}` }).click();
await page.getByText(`#${tripTag}`).waitFor({ state: "detached" });
// Purposes and people (item 21b): archive and restore a seeded purpose; see yourself listed.
await page.goto(`${base}/app/purposes`);
await page.getByRole("button", { name: "Archive Other" }).click();
await page.getByText("Other (archived)").waitFor();
await page.getByRole("button", { name: "Restore Other" }).click();
await page.getByText("Other (archived)").waitFor({ state: "detached" });
await page.goto(`${base}/app/people`);
await page.getByRole("button", { name: "Rename Dev Member" }).waitFor();
const failedTrips = tripRequests.filter(([, , status]) => status >= 400);
const sawMap = tripRequests.some(([, path]) => path === "/api/v1/trips/map");
const routed = tripRequests.some(([m, path, status]) => m === "POST" && path === "/api/v1/routing/route" && status === 200);
if (failedTrips.length || !sawMap || !routed) throw new Error(`trip requests: ${JSON.stringify(tripRequests.slice(0, 20))}`);
// The list as a working tool (item 21a): two trips made through the API are found with the
// header search ("/"), selected with the keyboard (j, x, Shift+J) and tagged with a new tag in
// one bulk request. The trips and the tag are deleted again.
const api = async (method, path, data) => {
  const token = (await context.cookies()).find((c) => c.name === "csrftoken")?.value ?? "";
  const r = await page.request.fetch(`${base}${path}`, { method, data, headers: { "X-CSRFToken": token } });
  if (!r.ok()) throw new Error(`${method} ${path}: ${r.status()}`);
  return r.status() === 204 ? null : r.json();
};
const bulkTitle = `E2E bulk ${Date.now()}`;
const bulkTag = `e2e-bulk-${Date.now()}`;
const bulkTrips = [
  await api("POST", "/api/v1/trips", { title: `${bulkTitle} A`, start_date: "2023-06-01", end_date: "2023-06-02" }),
  await api("POST", "/api/v1/trips", { title: `${bulkTitle} B`, start_date: "2023-06-03", end_date: "2023-06-04" }),
];
try {
  await page.getByRole("link", { name: "Trips" }).click();
  await page.keyboard.press("/");
  await page.keyboard.type(bulkTitle);
  await page.keyboard.press("Enter");
  await page.getByText("2 trips", { exact: true }).waitFor();
  // The status filter (item 21b's TripStatus fix): both trips are confirmed.
  await page.getByRole("combobox", { name: /^Status/ }).selectOption("confirmed");
  await page.waitForURL(/status=confirmed/);
  await page.getByText("2 trips", { exact: true }).waitFor();
  await page.evaluate(() => document.activeElement?.blur()); // list keys don't work in a field
  // Newest first: j puts the cursor on B, x selects it, Shift+J extends the selection to A.
  await page.keyboard.press("j");
  await page.keyboard.press("x");
  await page.keyboard.press("Shift+J");
  await page.getByText("2 selected", { exact: true }).waitFor();
  await page.keyboard.press("t");
  await page.getByLabel("New tag name").fill(bulkTag);
  await page.getByRole("button", { name: "Add tag" }).click();
  await page.getByText("Tag added: 2 trips updated.").waitFor();
  for (const suffix of ["A", "B"]) {
    await page.locator("li", { hasText: `${bulkTitle} ${suffix}` }).getByText(`#${bulkTag}`).waitFor();
  }
  await page.keyboard.press("f");
  await page.waitForTimeout(1000);
  await page.screenshot({ path: "out/trip-list-bulk.png" });
  // Esc closes the tag panel, a second Esc clears the selection.
  await page.keyboard.press("Escape");
  await page.keyboard.press("Escape");
  await page.getByText("2 selected", { exact: true }).waitFor({ state: "detached" });
} finally {
  for (const trip of bulkTrips) await api("DELETE", `/api/v1/trips/${trip.id}`).catch(() => {});
  const tag = (await api("GET", "/api/v1/tags")).find((t) => t.name === bulkTag);
  if (tag) await api("DELETE", `/api/v1/tags/${tag.id}`);
}
// The raw-history map (milestone 2.3): point and segment tiles and the coverage strip load for
// the signed-in user, with no failed history requests.
const historyRequests = [];
page.on("response", (r) => {
  const path = new URL(r.url()).pathname;
  if (path.startsWith("/api/v1/history/")) historyRequests.push([path, r.status()]);
});
const sawTiles = () => historyRequests.some(([path]) => path.startsWith("/api/v1/history/tiles/"));
const sawCoverage = () => historyRequests.some(([path]) => path === "/api/v1/history/coverage");
const historyStart = Date.now();
await page.goto(`${base}/app/history?from=2025-03-01&to=2025-03-02`);
await page.getByRole("img", { name: /Days with location history/ }).waitFor({ timeout: 20000 });
await page.locator("canvas.maplibregl-canvas").waitFor({ timeout: 20000 });
// Item 43f: wait for the first history tile's answer rather than a fixed 4 s. MapLibre asks for
// the history tiles only after it has loaded the hosted basemap style (OpenFreeMap, over the
// internet), so on a slow link or a busy host the old sleep could end before any tile request.
// The limit is generous because the wait ends at the first tile.
await until(() => sawTiles() && sawCoverage(), 60000, () => `history tiles and coverage: ${JSON.stringify(historyRequests.slice(0, 12))}`);
historyTilesMs = Date.now() - historyStart;
await page.waitForTimeout(1500); // let the tiles draw for the screenshot
await page.screenshot({ path: "out/history-map.png" });
const failed = historyRequests.filter(([, status]) => status >= 400);
if (failed.length) {
  throw new Error(`history map requests: ${JSON.stringify(historyRequests.slice(0, 12))}`);
}
const mobile = await browser.newContext({ viewport: { width: 400, height: 800 }, hasTouch: true, isMobile: true, storageState: await context.storageState() });
const m = await mobile.newPage();
await m.addInitScript(() => localStorage.setItem("shell_override", "mobile"));
await m.goto(`${base}/app/`);
await m.locator("canvas.maplibregl-canvas").waitFor({ timeout: 20000 });
await m.waitForTimeout(3000);
await m.screenshot({ path: "out/mobile.png" });
await m.goto(`${base}/app/history?from=2025-03-01&to=2025-03-02`);
await m.getByRole("img", { name: /Days with location history/ }).waitFor({ timeout: 20000 });
await m.waitForTimeout(3000);
await m.screenshot({ path: "out/mobile-history.png" });
// The mobile shell's catalog (item 30, D-150) on a phone-sized touch viewport: make a trip, find
// it from the Trips tab, open it, tag it and write and edit a note, then clean up from the Me tab.
const tabBar = m.getByRole("navigation", { name: "Tabs" });
const mTitle = `E2E mobile trip ${Date.now()}`;
await tabBar.getByRole("link", { name: "Trips" }).tap();
await m.getByRole("link", { name: "New trip" }).tap();
await m.getByLabel("Title", { exact: true }).fill(mTitle);
await m.getByLabel("Start date").fill("2024-07-01");
await m.getByLabel("End date").fill("2024-07-02");
await m.getByRole("button", { name: "Create trip" }).tap();
await m.waitForURL(/\/app\/trips\/\d+\/edit$/);
await tabBar.getByRole("link", { name: "Trips" }).tap();
await m.waitForURL(/\/app\/trips$/);
await m.getByRole("searchbox", { name: "Search trip titles" }).fill(mTitle);
await m.getByRole("list", { name: "Trips" }).getByRole("link", { name: new RegExp(mTitle) }).tap();
await m.getByRole("heading", { name: mTitle }).waitFor();
const mTag = `e2e-mobile-${Date.now()}`;
await m.getByLabel("Tag name").fill(mTag);
await m.getByRole("button", { name: "Tag", exact: true }).tap();
await m.getByRole("region", { name: "Tags" }).getByText(`#${mTag}`).waitFor();
const mNotes = m.getByRole("region", { name: "Notes" });
await mNotes.getByRole("button", { name: "Add note" }).tap();
await mNotes.getByLabel("Note", { exact: true }).fill("E2E mobile note");
await mNotes.getByRole("form", { name: "New note" }).getByRole("button", { name: "Add note" }).tap();
await mNotes.getByText("E2E mobile note", { exact: true }).waitFor();
await mNotes.getByRole("button", { name: "Edit note by Dev Member" }).tap();
await mNotes.getByLabel("Note", { exact: true }).fill("E2E mobile note (edited)");
await mNotes.getByRole("button", { name: "Save note" }).tap();
await mNotes.getByText("E2E mobile note (edited)", { exact: true }).waitFor();
const mPhotos = m.getByRole("region", { name: "Photos" });
await mPhotos.getByTestId("photo-input").setInputFiles(syntheticPhoto("e2e-mobile.png"));
await thumbnailLoaded(m, mPhotos);
await m.waitForTimeout(1500);
await m.screenshot({ path: "out/mobile-trip.png" });
// The account pages live on the Me tab: delete the tag there, then the trip (the Trips tab
// brings the trip page back).
await tabBar.getByRole("link", { name: "Me" }).tap();
await m.getByRole("link", { name: "My tags" }).tap();
m.once("dialog", (dialog) => dialog.accept());
await m.getByRole("button", { name: `Delete #${mTag}` }).tap();
await m.getByText(`#${mTag}`).waitFor({ state: "detached" });
await tabBar.getByRole("link", { name: "Trips" }).tap();
await m.getByRole("heading", { name: mTitle }).waitFor();
m.once("dialog", (dialog) => dialog.accept());
await m.getByRole("button", { name: "Delete", exact: true }).tap();
await m.waitForURL(/\/app\/trips$/);
// Tracker ingestion (milestone 2.4): create a token on the trackers page, send one synthetic
// OwnTracks point with it, revoke it, and check the endpoint then refuses it. Each run leaves one
// revoked token and one point (Wichita city centre) in dev-member's history.
await page.locator("summary", { hasText: "Dev Member" }).click();
await page.getByRole("link", { name: "Location trackers" }).click();
await page.getByLabel("Name").fill("E2E phone");
await page.getByRole("button", { name: "Create token" }).click();
await page.getByAltText("Setup QR code").waitFor({ timeout: 10000 });
await page.screenshot({ path: "out/trackers.png" });
const secret = await page.getByLabel("Token").inputValue();
const point = { _type: "location", lat: 37.6922, lon: -97.3375, tst: Math.floor(Date.now() / 1000) - 60 };
const send = () => page.request.post(`${base}/api/v1/ingest/owntracks`, {
  data: point, headers: { Authorization: `Bearer ${secret}` },
});
const sent = await send();
if (sent.status() !== 200 || (await sent.text()) !== "[]") throw new Error(`ingest: ${sent.status()}`);
await page.getByRole("button", { name: /Done, hide the token/ }).click();
page.once("dialog", (dialog) => dialog.accept());
await page.locator("li", { hasText: "E2E phone" }).first().getByRole("button", { name: "Revoke" }).click();
await page.locator("li", { hasText: "E2E phone" }).first().getByText(/Revoked/).waitFor();
const refused = await send();
if (refused.status() !== 401) throw new Error(`revoked token answered ${refused.status()}`);
// Import a synthetic Timeline through the real UI: picker -> chunked upload -> worker -> summary.
await page.getByRole("link", { name: "History" }).click();
const chooser = page.waitForEvent("filechooser");
await page.getByRole("button", { name: /Import Google Timeline/ }).click();
// The batch id comes from this upload's own completion response, so the check below can't be
// satisfied by an earlier run's batch. A re-run uploads the same file again, which is reported
// as a duplicate.
const completed = page.waitForResponse(
  (r) => /\/api\/v1\/uploads\/[^/]+\/complete$/.test(r.url()) && r.request().method() === "POST",
  { timeout: 60000 },
);
await (await chooser).setFiles("fixtures/timeline-synthetic.json");
const completion = await completed;
if (completion.status() !== 202) throw new Error(`upload complete: ${completion.status()}`);
const batchId = (await completion.json()).id;
await page.getByRole("status").waitFor({ state: "detached", timeout: 60000 });
await page
  .locator(`li[data-import-id="${batchId}"]`)
  .getByText(/(new|unchanged) segments|already imported/)
  .waitFor({ timeout: 60000 });
await page.screenshot({ path: "out/history.png" });
// Tracking bake-off (item 12): open it from the history page, recompute the shown range, and
// check the comparison renders in both shells.
await page.getByRole("link", { name: "Tracking bake-off" }).click();
await page.getByRole("heading", { name: "Tracking bake-off" }).waitFor();
const recomputed = page.waitForResponse(
  (r) => r.url().endsWith("/api/v1/history/bakeoff/refresh") && r.request().method() === "POST",
);
await page.getByRole("button", { name: "Recompute" }).click();
if ((await recomputed).status() !== 200) throw new Error("bake-off recompute failed");
await page.getByRole("region", { name: "Comparison", exact: true }).waitFor();
// The trip comparison (item 22) says what it can, whatever this account's history holds.
await page.getByRole("region", { name: "Trip comparison" }).getByRole("heading", { name: "Trips" }).waitFor();
await page.screenshot({ path: "out/bakeoff.png" });
await m.goto(`${base}/app/history/bakeoff`);
await m.getByRole("region", { name: "Comparison", exact: true }).waitFor({ timeout: 20000 });
await m.screenshot({ path: "out/mobile-bakeoff.png" });
// Trip spreadsheet import (item 14c-2): upload the SYNTHETIC sheet, check the preview, tick the
// unticked options it offers, commit, open the trip, then delete it. The first run offers
// "create these people" (an unknown person in the sheet); later runs find the trip deleted and
// offer "re-create" instead. Both need the catalog step's Add me (the sheet says "me").
const sheetRequests = [];
page.on("response", (r) => {
  const path = new URL(r.url()).pathname;
  if (/^\/api\/v1\/imports\/\d+\/(trip-sheet|commit)$/.test(path)) sheetRequests.push([r.request().method(), path, r.status()]);
});
await page.getByRole("link", { name: "Trips" }).click();
await page.getByRole("link", { name: "Import", exact: true }).click();
await page.getByRole("heading", { name: "Import trips from a spreadsheet" }).waitFor();
// Flight exports (item 46a-1) live on the same page: the format picker offers both apps. No
// upload here: it would leave flights and candidate trips behind.
await page.getByRole("heading", { name: "Import flights from an app" }).waitFor();
const flightFormats = await page.getByRole("combobox", { name: "Format" }).locator("option").allTextContents();
if (!flightFormats.includes("MyFlightRadar24") || !flightFormats.includes("Flighty")) {
  throw new Error(`flight format picker lists ${flightFormats.join(", ")}`);
}
const sheetChooser = page.waitForEvent("filechooser");
await page.getByRole("button", { name: /Upload a trip spreadsheet/ }).click();
await (await sheetChooser).setFiles("fixtures/trip-sheet-synthetic.xlsx");
await page.waitForURL(/\/app\/imports\/\d+$/, { timeout: 60000 });
const sheetCard = page.getByRole("region", { name: "Tab E2E sheet trip" });
const openPreview = page.getByRole("link", { name: "Open that preview" });
// A run that stopped before committing leaves its preview open: the same bytes then point there.
await sheetCard.or(openPreview).first().waitFor({ timeout: 60000 });
if (await openPreview.isVisible()) {
  await openPreview.click();
  await sheetCard.waitFor({ timeout: 30000 });
}
const sheetBatchId = Number(page.url().match(/imports\/(\d+)/)[1]);
for (const option of [/^Create these people: E2E Sheet Cousin/, /^Re-create this trip/]) {
  const box = sheetCard.getByLabel(option);
  if (await box.count()) await box.check();
}
await page.getByRole("button", { name: "Show on map" }).click();
await page.waitForTimeout(2000);
await page.screenshot({ path: "out/trip-sheet-preview.png" });
await page.getByRole("button", { name: "Import 1 trip" }).click();
const sheetResults = page.getByRole("region", { name: "Import results" });
await sheetResults.getByText(/E2E sheet trip: (Imported: new trip|No changes)/).waitFor({ timeout: 30000 });
await sheetCard.getByText(/^(Imported: new trip|No changes)$/).waitFor();
await sheetResults.getByRole("link", { name: "Open" }).click();
await page.getByRole("heading", { name: "E2E sheet trip" }).waitFor();
await page.getByRole("region", { name: "Who went" }).getByText("E2E Sheet Cousin").waitFor();
await page.getByRole("region", { name: "Itinerary" }).getByText(/E2E Sheet Start → E2E Sheet Lake/).first().waitFor();
await page.screenshot({ path: "out/trip-sheet-trip.png" });
// Territory statistics (item 28): the imported trip's stops count once the worker has
// recomputed it (the page asks for that and polls), in both shells.
const sheetTripUrl = page.url();
await page.getByRole("link", { name: "Stats", exact: true }).click();
await page.getByRole("heading", { name: "Statistics" }).waitFor();
await page.getByTestId("count-country").filter({ hasNotText: /^0$/ }).waitFor({ timeout: 60000 });
await page.getByRole("tab", { name: /States and provinces/ }).click();
await page.getByRole("list", { name: "States and provinces" }).waitFor();
// Distances and flights (item 29): both sections load; the unit switch converts the total.
const distances = page.getByRole("region", { name: "Distances" });
await distances.getByTestId("distance-total").waitFor({ timeout: 20000 });
await distances.getByRole("button", { name: "Kilometres" }).click();
await distances.getByTestId("distance-total").filter({ hasText: / km$/ }).waitFor();
await distances.getByRole("button", { name: "Miles" }).click();
await distances.getByTestId("distance-total").filter({ hasText: / mi$/ }).waitFor();
const flightsSection = page.getByRole("region", { name: "Flights" });
await flightsSection.getByTestId("flight-flights").or(flightsSection.getByText(/^No flights/)).first().waitFor({ timeout: 20000 });
await page.waitForTimeout(1500);
await page.screenshot({ path: "out/stats.png" });
await distances.scrollIntoViewIfNeeded();
await page.screenshot({ path: "out/stats-distances.png" });
await m.goto(`${base}/app/me`);
await m.getByRole("link", { name: "Statistics" }).click();
await m.getByTestId("count-country").filter({ hasNotText: /^0$/ }).waitFor({ timeout: 20000 });
await m.getByRole("region", { name: "Distances" }).getByTestId("distance-total").waitFor({ timeout: 20000 });
await m.getByRole("region", { name: "Flights" }).waitFor();
await m.waitForTimeout(1500);
await m.screenshot({ path: "out/mobile-stats.png" });
await page.goto(sheetTripUrl);
await page.getByRole("heading", { name: "E2E sheet trip" }).waitFor();
// The same preview in the mobile shell (the batch is done now: outcomes, no import button).
await m.goto(`${base}/app/imports/${sheetBatchId}`);
await m.getByRole("region", { name: "Tab E2E sheet trip" }).waitFor({ timeout: 20000 });
await m.waitForTimeout(2000);
await m.screenshot({ path: "out/mobile-trip-sheet.png" });
// A review flag (rule 7, item 19): edit the trip in the app, import a changed copy of the sheet
// (other notes, one more stop), and the trip is sent to review instead of changed; the trip page
// links to the flag, whose panel applies part of the sheet (item 43g: the notes, not the stop)
// and resolves it. The trip, both batches and the flag go with the cleanup below.
const sheetTripId = Number(sheetTripUrl.match(/trips\/(\d+)/)[1]);
await api("PATCH", `/api/v1/trips/${sheetTripId}`, { notes: "Edited in the app by the e2e." });
await page.goto(`${base}/app/imports`);
await page.getByRole("heading", { name: "Import trips from a spreadsheet" }).waitFor();
const changedChooser = page.waitForEvent("filechooser");
await page.getByRole("button", { name: /Upload a trip spreadsheet/ }).click();
await (await changedChooser).setFiles("fixtures/trip-sheet-synthetic-changed.xlsx");
await page.waitForURL(/\/app\/imports\/\d+$/, { timeout: 60000 });
await sheetCard.or(openPreview).first().waitFor({ timeout: 60000 });
if (await openPreview.isVisible()) {
  await openPreview.click();
  await sheetCard.waitFor({ timeout: 30000 });
}
await sheetCard.getByText("Review: edited in the app").waitFor({ timeout: 30000 });
await page.getByRole("button", { name: "Import 1 trip" }).click();
await sheetCard.getByText("Sent to review").waitFor({ timeout: 30000 });
await page.goto(sheetTripUrl);
await page.getByRole("heading", { name: "E2E sheet trip" }).waitFor();
await page.getByRole("link", { name: "Review the changes" }).click();
const flagRow = page
  .getByRole("region", { name: "Changed since you confirmed" })
  .getByRole("listitem", { name: "Flag on E2E sheet trip" });
await flagRow.getByText(/A trip spreadsheet you imported says something else/).waitFor({ timeout: 20000 });
const applyPanel = flagRow.getByTestId("sheet-apply");
await applyPanel.getByRole("checkbox", { name: /E2E Sheet Overlook/ }).waitFor({ timeout: 20000 });
await applyPanel.getByRole("checkbox", { name: /E2E Sheet Overlook/ }).uncheck();
await page.screenshot({ path: "out/review-flag.png" });
await applyPanel.getByRole("button", { name: "Apply 1 change" }).click();
await flagRow.waitFor({ state: "detached", timeout: 20000 });
await page.goto(sheetTripUrl);
await page.getByRole("heading", { name: "E2E sheet trip" }).waitFor();
await page.getByText("Changed in the sheet.").waitFor({ timeout: 20000 });
if (await page.getByText("E2E Sheet Overlook").count()) throw new Error("the unticked stop was applied");
if (await page.getByRole("link", { name: "Review the changes" }).count()) throw new Error("the flag is still open");
page.once("dialog", (dialog) => dialog.accept());
await page.getByRole("button", { name: "Delete" }).click();
await page.waitForURL(/\/app\/trips$/);
const failedSheet = sheetRequests.filter(([, , status]) => status >= 400);
const committed = sheetRequests.some(([m, path, status]) => m === "POST" && path.endsWith("/commit") && status === 200);
if (failedSheet.length || !committed) throw new Error(`trip sheet requests: ${JSON.stringify(sheetRequests)}`);
// Home history (item 16): import a SYNTHETIC Timeline of 30 nights at one place (built by
// scripts/make_e2e_home_timeline.py), detect, confirm the suggested home, add a childhood home by
// hand (town search, years) and see the gap between them flagged; then delete both. Leftovers of
// a run that stopped midway (the fixture's January 2020 home, "E2E" homes) go first, since a
// confirmed home would stop the suggestion from coming back.
const homeLeftovers = async () => {
  const rows = await api("GET", "/api/v1/home-periods?status=suggested&status=confirmed&status=rejected");
  for (const row of rows) {
    if (row.editable && (row.label.startsWith("E2E") || (row.valid_from ?? "").startsWith("2020-01"))) {
      await api("DELETE", `/api/v1/home-periods/${row.id}`);
    }
  }
};
await homeLeftovers();
await page.getByRole("link", { name: "History" }).click();
const homesChooser = page.waitForEvent("filechooser");
await page.getByRole("button", { name: /Import Google Timeline/ }).click();
const homesUpload = page.waitForResponse(
  (r) => /\/api\/v1\/uploads\/[^/]+\/complete$/.test(r.url()) && r.request().method() === "POST",
  { timeout: 60000 },
);
await (await homesChooser).setFiles("fixtures/timeline-homes-synthetic.json");
const homesBatch = (await (await homesUpload).json()).id;
await page
  .locator(`li[data-import-id="${homesBatch}"]`)
  .getByText(/(new|unchanged) segments|already imported/)
  .waitFor({ timeout: 60000 });
await page.goto(`${base}/app/homes`);
await page.getByRole("heading", { name: "Homes" }).waitFor();
await page.getByRole("button", { name: "Detect again" }).click();
await page.getByRole("status").filter({ hasText: /Looking for homes|already waiting/ }).waitFor();
const homeSuggestion = page.getByRole("listitem", { name: /^Suggested Home .*2020/ });
await homeSuggestion.waitFor({ timeout: 90000 });
await homeSuggestion.getByText(/Slept here \d+ nights/).waitFor();
await page.screenshot({ path: "out/homes-suggestion.png" });
await homeSuggestion.getByRole("button", { name: "Confirm" }).click();
await homeSuggestion.waitFor({ state: "detached" });
const homesTimeline = page.getByRole("region", { name: "Timeline" });
await homesTimeline.getByText(/2020/).first().waitFor();
await page.getByRole("link", { name: "Add a home" }).click();
const homeForm = page.getByRole("form", { name: "Add a home" });
await homeForm.getByLabel("Name", { exact: true }).fill("E2E childhood home");
await homeForm.getByLabel("Find a town or city").fill("Wichita");
await homeForm.getByRole("button", { name: /^Wichita, Kansas/ }).first().click();
await homeForm.getByTestId("home-pin").getByText(/near Wichita/).waitFor();
await page.locator(".maplibregl-marker").waitFor();
await homeForm.getByLabel("From year").fill("1985");
await homeForm.getByLabel("To year").fill("1995");
await homeForm.getByRole("button", { name: "Save" }).click();
await page.waitForURL(/\/app\/homes\?person=\d+$/);
await homesTimeline.getByRole("listitem", { name: "Home E2E childhood home" }).waitFor();
await homesTimeline.getByText(/Gap:/).first().waitFor();
await page.waitForTimeout(1500);
await page.screenshot({ path: "out/homes.png" });
// The same page in the mobile shell, from the Me tab.
await m.goto(`${base}/app/me`);
await m.getByRole("link", { name: "Homes" }).tap();
await m.getByRole("region", { name: "Timeline" }).getByText(/Gap:/).first().waitFor({ timeout: 20000 });
await m.screenshot({ path: "out/mobile-homes.png" });
page.once("dialog", (dialog) => dialog.accept());
await page.getByRole("button", { name: "Delete E2E childhood home" }).click();
await homesTimeline.getByRole("listitem", { name: "Home E2E childhood home" }).waitFor({ state: "detached" });
await homeLeftovers();
// The review queue (item 19): import a SYNTHETIC fortnight with two road trips (built by
// scripts/make_e2e_trip_timeline.py), add a home over it (nothing is detected without one,
// D-200), then accept the Kansas City trip and reject the Denver one with the keyboard. Its
// trips and home are deleted here; ./dev e2e's cleanup forgets the rejection, so the next run
// sees both again. Leftovers of a run that stopped midway go first.
const reviewFrom = "2019-06-01";
const reviewTo = "2019-06-15";
const reviewLeftovers = async () => {
  const homes = await api("GET", "/api/v1/home-periods?status=confirmed");
  for (const row of homes) {
    if (row.editable && row.label === "E2E review home") await api("DELETE", `/api/v1/home-periods/${row.id}`);
  }
  const confirmed = await api("GET", `/api/v1/trips?from=${reviewFrom}&to=${reviewTo}&status=confirmed`);
  for (const trip of confirmed.items ?? confirmed) {
    if (trip.source === "detected") await api("DELETE", `/api/v1/trips/${trip.id}`);
  }
};
await reviewLeftovers();
await page.getByRole("link", { name: "History" }).click();
const tripsChooser = page.waitForEvent("filechooser");
await page.getByRole("button", { name: /Import Google Timeline/ }).click();
const tripsUpload = page.waitForResponse(
  (r) => /\/api\/v1\/uploads\/[^/]+\/complete$/.test(r.url()) && r.request().method() === "POST",
  { timeout: 60000 },
);
await (await tripsChooser).setFiles("fixtures/timeline-trips-synthetic.json");
const tripsBatch = (await (await tripsUpload).json()).id;
await page
  .locator(`li[data-import-id="${tripsBatch}"]`)
  .getByText(/(new|unchanged) segments|already imported/)
  .waitFor({ timeout: 60000 });
const reviewHome = await api("POST", "/api/v1/home-periods", {
  lon: -99.3268, lat: 38.8792, label: "E2E review home", valid_from: "2019-05-25", valid_to: "2019-06-20",
});
await page.getByRole("link", { name: "Review suggested trips" }).click();
await page.getByRole("heading", { name: "Review", exact: true }).waitFor();
// Detection settings (item 22): a value out of range is refused in the form; the defaults
// saved run detection again.
const settings = page.getByTestId("detection-settings");
await settings.getByText("Detection settings").click();
const radius = settings.getByLabel(/^Home radius/);
await radius.fill("99999");
await settings.getByRole("button", { name: "Save and detect again" }).click();
await settings.getByText(/^Between /).waitFor();
await settings.getByRole("button", { name: "Use the defaults" }).click();
const savedSettings = page.waitForResponse(
  (r) => r.url().endsWith("/api/v1/review/settings") && r.request().method() === "PUT",
);
await settings.getByRole("button", { name: "Save and detect again" }).click();
if ((await savedSettings).status() !== 200) throw new Error("saving detection settings failed");
await settings.getByText(/^Saved\. Looking for trips again/).waitFor();
await page.screenshot({ path: "out/review-settings.png" });
await settings.getByText("Detection settings").click();
await page.getByRole("button", { name: "Detect again" }).click();
const suggestion = (day) =>
  page.getByRole("list", { name: "Suggested trips" }).getByRole("listitem", { name: /^Suggestion / }).filter({ hasText: day });
const kansasCity = suggestion("Jun 5, 2019");
await kansasCity.waitFor({ timeout: 120000 });
await suggestion("Jun 10, 2019").waitFor({ timeout: 60000 });
if ((await kansasCity.getAttribute("aria-current")) !== "true") await kansasCity.getByRole("button").first().click();
await kansasCity.getByRole("list", { name: "Why it's suggested" }).getByText(/2 nights away from home/).waitFor();
await page.waitForTimeout(2500);
await page.screenshot({ path: "out/review.png" });
await page.keyboard.press("a");
await page.getByRole("status").filter({ hasText: /: confirmed and locked\.$/ }).waitFor({ timeout: 20000 });
const accepted = page.getByRole("region", { name: "Accepted here" });
const acceptedHref = await accepted.getByRole("link").first().getAttribute("href");
const denver = suggestion("Jun 10, 2019");
await denver.and(page.locator("[aria-current=true]")).waitFor();
await page.keyboard.press("r");
await page.getByRole("group", { name: "Confirm reject" }).waitFor();
await page.keyboard.press("r");
await page.getByRole("status").filter({ hasText: /^Rejected / }).waitFor({ timeout: 20000 });
await denver.waitFor({ state: "detached" });
await page.screenshot({ path: "out/review-done.png" });
// The same page in the mobile shell, from the History tab.
await m.goto(`${base}/app/history`);
await m.getByRole("link", { name: "Review suggested trips" }).tap();
await m.getByRole("heading", { name: "Review", exact: true }).waitFor({ timeout: 20000 });
await m.waitForTimeout(1000);
await m.screenshot({ path: "out/mobile-review.png" });
// The bake-off's trip comparison over the same fortnight, with the home in place (item 22):
// Google's history finds the trips; there's no self-hosted tracking then.
const comparison = await api("GET", `/api/v1/history/bakeoff/trips?from=${reviewFrom}&to=${reviewTo}`);
if (!["ok", "no_tracking", "no_overlap"].includes(comparison.status)) {
  throw new Error(`trip comparison: ${comparison.status}`);
}
await api("DELETE", `/api/v1/trips/${Number(acceptedHref.match(/trips\/(\d+)/)[1])}`);
await api("DELETE", `/api/v1/home-periods/${reviewHome.id}`);
await reviewLeftovers();
// Roles and contributions (item 33, D-300): dev-admin's trip with dev-member on it. dev-member
// adds a note and a leg of their own on the trip page and is offered nothing that edits the
// owner's trip; dev-admin then sees both attributed to dev-member, with no Edit on either. Each
// signs in in their own browser context; the trip, and everything on it, is deleted at the end.
const adminContext = await browser.newContext({ viewport: { width: 1400, height: 850 } });
const a = await adminContext.newPage();
await a.addInitScript(() => localStorage.setItem("shell_override", "desktop"));
await a.goto(`${base}/app/`);
await a.waitForLoadState("networkidle");
if (!a.url().includes(`:${oidcPort}`)) await a.getByRole("link", { name: "Sign in" }).click();
await a.waitForURL((u) => u.port === oidcPort);
await a.locator("input[name=username]").fill("dev-admin");
await a.locator("input[type=submit]").click();
await a.waitForURL(/\/app\//);
await firstLogin(a);
const adminApi = async (method, path, data) => {
  const token = (await adminContext.cookies()).find((c) => c.name === "csrftoken")?.value ?? "";
  const r = await a.request.fetch(`${base}${path}`, { method, data, headers: { "X-CSRFToken": token } });
  if (!r.ok()) throw new Error(`dev-admin ${method} ${path}: ${r.status()}`);
  return r.status() === 204 ? null : r.json();
};
const memberMe = await api("GET", "/api/v1/me");
if (!memberMe.person_id) throw new Error("dev-member has no person (the catalog step's Add me)");
const shared = await adminApi("POST", "/api/v1/trips", {
  title: `E2E shared ${Date.now()}`,
  start_date: "2024-06-01",
  end_date: "2024-06-03",
  visibility: "participants",
});
const absent = async (locator, what) => {
  if (await locator.count()) throw new Error(`${what} was offered to a participant`);
};
let transferred = null;
try {
  await adminApi("POST", `/api/v1/trips/${shared.id}/participants`, { person_id: memberMe.person_id });
  await adminApi("POST", `/api/v1/trips/${shared.id}/legs`, {
    mode: "drive",
    origin_label: "E2E Owner Start",
    destination_label: "E2E Owner End",
  });
  // dev-member, a participant: contributes, and can't touch the owner's trip or leg.
  await page.goto(`${base}/app/trips/${shared.id}`);
  await page.getByRole("heading", { name: shared.title }).waitFor({ timeout: 20000 });
  await page.getByText("E2E Owner Start").first().waitFor();
  await absent(page.getByRole("link", { name: "Edit", exact: true }), "Edit (the trip)");
  await absent(page.getByRole("button", { name: "Delete", exact: true }), "Delete (the trip)");
  await absent(page.getByRole("button", { name: "Edit who went" }), "Edit who went");
  await absent(page.getByRole("button", { name: /^(Edit|Delete) Drive E2E Owner Start/ }), "the owner's leg");
  await page.getByRole("button", { name: "Add note" }).click();
  const noteForm = page.getByRole("form", { name: "New note" });
  await noteForm.getByLabel("Note", { exact: true }).fill("E2E participant note");
  await noteForm.getByRole("button", { name: "Add note" }).click();
  await page.getByText("E2E participant note").waitFor();
  await page.getByRole("button", { name: "Add my leg" }).click();
  const legForm = page.getByRole("form", { name: "New leg" });
  await legForm.getByLabel("From (label)").fill("E2E Member Start");
  await legForm.getByLabel("To (label)").fill("E2E Member End");
  await legForm.getByRole("button", { name: "Add leg" }).click();
  await page.getByText(/E2E Member Start\s+→\s+E2E Member End/).waitFor();
  await page.getByText(/added by Dev Member/).waitFor();
  await page.getByRole("button", { name: /^Edit Drive E2E Member Start/ }).waitFor();
  await page.waitForTimeout(1000);
  await page.screenshot({ path: "out/participant-trip.png" });
  // The edit page refuses in words, not with a broken form.
  await page.goto(`${base}/app/trips/${shared.id}/edit`);
  await page.getByText("You can't edit this trip.").waitFor({ timeout: 20000 });
  // dev-admin, the owner: sees both contributions by their author and can't edit them.
  await a.goto(`${base}/app/trips/${shared.id}`);
  await a.getByRole("heading", { name: shared.title }).waitFor({ timeout: 20000 });
  await a.getByText("E2E participant note").waitFor();
  await a.getByText(/added by Dev Member/).waitFor();
  await absent(a.getByRole("button", { name: /^Edit note by Dev Member/ }), "Edit on dev-member's note (to the owner)");
  await absent(a.getByRole("button", { name: /^(Edit|Delete) Drive E2E Member Start/ }), "dev-member's leg (to the owner)");
  await a.screenshot({ path: "out/owner-sees-contributions.png" });
  // Transfers (item 35, D-360): dev-member offers a SYNTHETIC trip of their own to dev-admin on
  // its page; dev-admin accepts it on Transfers and owns it (the trip is deleted below).
  transferred = await api("POST", "/api/v1/trips", {
    title: `E2E transfer ${Date.now()}`,
    start_date: "1998-03-01",
    end_date: "1998-03-02",
    visibility: "private",
  });
  const adminMe = await adminApi("GET", "/api/v1/me");
  await page.goto(`${base}/app/trips/${transferred.id}`);
  await page.getByRole("heading", { name: transferred.title }).waitFor({ timeout: 20000 });
  await page.getByRole("button", { name: "Offer…" }).click();
  const offerForm = page.getByRole("form", { name: "Offer to someone" });
  await offerForm.getByLabel("Who").selectOption({ label: adminMe.display_name || `Account ${adminMe.id}` });
  await offerForm.getByRole("button", { name: "Offer", exact: true }).click();
  await page.getByText(/Nothing changes until they/).waitFor();
  await a.goto(`${base}/app/transfers`);
  const incoming = a.getByRole("region", { name: "Offer", exact: true }).filter({ hasText: transferred.title });
  await incoming.waitFor({ timeout: 20000 });
  await a.screenshot({ path: "out/transfer-offer.png" });
  await incoming.getByRole("button", { name: "Accept", exact: true }).click();
  await incoming.waitFor({ state: "detached", timeout: 20000 }); // answered: moves to "Earlier offers"
  const moved = await adminApi("GET", `/api/v1/trips/${transferred.id}`);
  if (moved.owner.id !== adminMe.id || !moved.is_owner) throw new Error("the transfer didn't change the owner");
  const before = await page.request.fetch(`${base}/api/v1/trips/${transferred.id}`);
  if (before.status() !== 404) throw new Error(`the old owner still sees the private trip (${before.status()})`);
} finally {
  await adminApi("DELETE", `/api/v1/trips/${shared.id}`).catch((e) => log.push(String(e)));
  if (transferred) {
    // Whoever owns it now deletes it (dev-admin after the accept; dev-member if it failed).
    await adminApi("DELETE", `/api/v1/trips/${transferred.id}`).catch(() =>
      api("DELETE", `/api/v1/trips/${transferred.id}`).catch((e) => log.push(String(e))),
    );
  }
  await adminContext.close();
}
// Duplicates (item 34, D-320): two overlapping SYNTHETIC trips of dev-member's. The later one's
// page offers to merge it with the earlier one; the merge page previews it (the earlier one
// stays, phases.md 8.3) and merges; the survivor then has the other's leg and the other trip is
// gone. Both are deleted at the end (whichever still exists).
const dupTitle = `E2E duplicate ${Date.now()}`;
const dupFirst = await api("POST", "/api/v1/trips", { title: `${dupTitle} first`, start_date: "1999-08-01", end_date: "1999-08-04" });
const dupSecond = await api("POST", "/api/v1/trips", { title: `${dupTitle} second`, start_date: "1999-08-02", end_date: "1999-08-04" });
try {
  await api("POST", `/api/v1/trips/${dupSecond.id}/legs`, {
    mode: "drive",
    origin_label: "E2E Dup Start",
    destination_label: "E2E Dup End",
  });
  await page.goto(`${base}/app/trips/${dupSecond.id}`);
  await page.getByRole("heading", { name: `${dupTitle} second` }).waitFor({ timeout: 20000 });
  const offer = page.getByRole("listitem", { name: `Looks like ${dupTitle} first` });
  await offer.waitFor({ timeout: 20000 });
  await offer.getByRole("link", { name: "Merge…" }).click();
  const plan = page.getByRole("region", { name: "What will happen" });
  await plan.waitFor({ timeout: 20000 });
  await plan.getByText(/1 leg with their saved routes/).waitFor();
  await page.screenshot({ path: "out/merge-preview.png" });
  await plan.getByRole("button", { name: "Merge", exact: true }).click();
  await page.waitForURL(new RegExp(`/trips/${dupFirst.id}$`), { timeout: 20000 });
  await page.getByRole("heading", { name: `${dupTitle} first` }).waitFor();
  await page.getByText(/E2E Dup Start\s+→\s+E2E Dup End/).waitFor();
  await page.screenshot({ path: "out/merged-trip.png" });
  const gone = await page.request.fetch(`${base}/api/v1/trips/${dupSecond.id}`);
  if (gone.status() !== 404) throw new Error(`the merged-away trip answers ${gone.status()}`);
  const survivor = await api("GET", `/api/v1/trips/${dupFirst.id}`);
  if (survivor.legs.length !== 1 || survivor.end_date !== "1999-08-04") {
    throw new Error(`survivor: ${survivor.legs.length} legs, ends ${survivor.end_date}`);
  }
} finally {
  for (const trip of [dupFirst, dupSecond]) await api("DELETE", `/api/v1/trips/${trip.id}`).catch(() => {});
}
// Public sharing (item 38, D-420): a SYNTHETIC trip with private notes, a stop whose place has a
// private name and address, and a leg with private labels is shared as an unlisted link from its
// Sharing section (after the preview); a fresh, signed-out browser context opens the link and
// sees the trip and its public note but none of the private sentinels, and the leg's drawn route
// on the interactive map (item 39); sharing is turned off, the link answers 404 at once, and the
// trip is deleted.
const shareTitle = `E2E public ${Date.now()}`;
const SENTINEL = "E2E-PRIVATE-SENTINEL";
const shareTrip = await api("POST", "/api/v1/trips", {
  title: shareTitle,
  start_date: "1998-07-01",
  end_date: "1998-07-03",
  notes: `${SENTINEL} trip notes`,
});
let anon;
try {
  await api("POST", `/api/v1/trips/${shareTrip.id}/notes`, { body: `${SENTINEL} note`, public_consent: false });
  await api("POST", `/api/v1/trips/${shareTrip.id}/notes`, { body: "E2E public note", public_consent: true });
  await api("POST", `/api/v1/trips/${shareTrip.id}/stops`, {
    kind: "lodging",
    place: { name: `E2E ${SENTINEL} inn`, address: `${SENTINEL} street`, lon: -96.2, lat: 37.69 },
    notes: `${SENTINEL} stop notes`,
  });
  const shareLeg = await api("POST", `/api/v1/trips/${shareTrip.id}/legs`, {
    mode: "drive",
    origin_label: `E2E ${SENTINEL} from`,
    destination_label: "E2E to",
    notes: `${SENTINEL} leg notes`,
  });
  // A drawn route, so the public page has a line for its interactive map (item 39).
  const drawn = [[-96.2, 37.69], [-95.9, 37.8], [-95.6, 37.95], [-95.3, 38.05]];
  await api("POST", `/api/v1/legs/${shareLeg.id}/routes/edited`, {
    pieces: [{ source: "drawn", coordinates: drawn }],
    waypoints: [drawn[0], drawn.at(-1)],
  });
  await page.goto(`${base}/app/trips/${shareTrip.id}`);
  const sharing = page.getByRole("region", { name: "Public sharing" });
  await sharing.waitFor({ timeout: 20000 });
  await sharing.getByRole("button", { name: "Preview" }).click();
  const preview = sharing.getByRole("article", { name: "Public page preview" });
  await preview.getByText("E2E public note").waitFor({ timeout: 20000 });
  if ((await preview.innerText()).includes(SENTINEL)) throw new Error("a private sentinel in the preview");
  await sharing.getByLabel(/Anyone with the link/).check();
  await sharing.getByRole("button", { name: "Save sharing" }).click();
  const link = sharing.getByRole("link", { name: /\/t\/[A-Za-z0-9_-]{22}$/ });
  await link.waitFor({ timeout: 20000 });
  const publicUrl = await link.getAttribute("href");
  await page.screenshot({ path: "out/sharing.png" });
  // A fresh browser context: no session, no cookies, nothing of dev-member's.
  anon = await browser.newContext({ viewport: { width: 1000, height: 800 } });
  const visitor = await anon.newPage();
  const shown = await visitor.goto(publicUrl);
  if (shown.status() !== 200) throw new Error(`the public page answered ${shown.status()}`);
  const headers = shown.headers();
  if (!String(headers["x-robots-tag"]).includes("noindex")) throw new Error("the public page lacks noindex");
  if (headers["set-cookie"]) throw new Error("the public page set a cookie");
  const html = await shown.text();
  if (!html.includes(shareTitle) || !html.includes("E2E public note")) throw new Error("the public page lacks the trip");
  if (html.includes(SENTINEL)) throw new Error("a private sentinel on the public page");
  // The interactive map (item 39, D-440): drawn from the page's own map data, anonymously.
  const mapData = await visitor.request.get(`${new URL(publicUrl).origin}${new URL(publicUrl).pathname}/map`);
  if (mapData.status() !== 200) throw new Error(`the map data answered ${mapData.status()}`);
  const lines = await mapData.json();
  if (!lines.features?.length || JSON.stringify(lines).includes(SENTINEL)) throw new Error("bad map data");
  if (mapData.headers()["set-cookie"]) throw new Error("the map data set a cookie");
  await visitor.locator('#public-map[data-state="ready"]').waitFor({ timeout: 30000 });
  await visitor.locator("#public-map canvas.maplibregl-canvas").waitFor();
  await visitor.screenshot({ path: "out/public-trip.png" });
  await api("PUT", `/api/v1/trips/${shareTrip.id}/sharing`, { mode: "off" });
  const after = await visitor.goto(publicUrl);
  if (after.status() !== 404) throw new Error(`the withdrawn page answered ${after.status()}`);
} finally {
  if (anon) await anon.close();
  await api("DELETE", `/api/v1/trips/${shareTrip.id}`).catch((e) => log.push(String(e)));
}
} catch (e) {
  await page.screenshot({ path: "out/failure.png" }).catch(() => {});
  console.log(JSON.stringify({ failedAt: page.url(), consoleErrors: log, body: (await page.locator("body").innerText().catch(() => "")).slice(0, 400), error: String(e).slice(0, 300) }));
  await browser.close();
  process.exit(1);
}
// Known and harmless: the signed-out /me probe (401), COOP ignored on plain-HTTP dev origins,
// and MapLibre's minified AbortError names logged when tile requests are cancelled.
const benign = [/status of 401/, /Cross-Origin-Opener-Policy/, /^[A-Za-z]{1,3}$/];
const unexpected = log.filter((line) => !benign.some((pattern) => pattern.test(line)));
console.log(JSON.stringify({ ok: true, historyTilesMs, unexpectedConsoleErrors: unexpected }));
await browser.close();
