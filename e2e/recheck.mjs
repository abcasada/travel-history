// The hourly provider re-check in the browser (D-108, D-120): `./dev e2e --recheck`, on a stack
// whose .env sets a short OIDC_SESSION_RECHECK_SECONDS (a lane; the dev default 0 is off).
//   1. once the session is due, a save still lands (the grace for writes, D-122), and the next read
//      (opening Trips) sends the SPA straight to the provider (no Sign in screen); the sign-in comes
//      back to the same page and the save is there;
//   2. a second re-check within a minute shows the Sign in screen instead (the loop guard);
//   3. in a new tab (its own guard): a stop being added when the check falls due survives a place
//      search's refused read (the redirect waits, D-131); saving it lands and then signs in;
//   4. in another tab, past the grace: the save is refused, the notice says so and the input
//      stays; signing in again in a new tab lets the same save land here, with no redirect.
// The save is a preference (`e2e_recheck`) of dev-member's, left behind on purpose (harmless);
// steps 3–4 delete the trip they make.
// The mock provider asks for a user name each time; Authentik answers silently while its own
// session lasts.
import { chromium } from "playwright-core";
const base = process.argv[2];
const cdpPort = process.env.CDP_PORT || "9222";
const oidcPort = process.env.OIDC_PORT || "8781";
const recheck = Number(process.env.RECHECK_SECONDS || "0");
if (!(recheck > 0 && recheck <= 20)) {
  console.log(JSON.stringify({ ok: false, error: `needs OIDC_SESSION_RECHECK_SECONDS between 1 and 20 in .env (got ${recheck})` }));
  process.exit(1);
}
const browser = await chromium.connectOverCDP(`http://127.0.0.1:${cdpPort}`);
const context = await browser.newContext({ viewport: { width: 1400, height: 850 } });
const page = await context.newPage();
const atProvider = (u) => u.port === oidcPort;
async function signInAtProvider(tab = page) {
  await tab.locator("input[name=username]").fill("dev-member");
  await tab.locator("input[type=submit]").click();
}
function trackLogins(tab) {
  const seen = [];
  tab.on("request", (r) => {
    const u = new URL(r.url());
    if (u.pathname === "/auth/login") seen.push(u.searchParams.get("next"));
  });
  return seen;
}
async function api(tab, method, path, body) {
  return tab.evaluate(
    async ([method, path, body]) => {
      const csrf = document.cookie.split("; ").find((c) => c.startsWith("csrftoken="))?.slice(10) ?? "";
      const response = await fetch(path, {
        method,
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRFToken": decodeURIComponent(csrf) },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      const text = await response.text();
      return { status: response.status, body: text ? JSON.parse(text) : null };
    },
    [method, path, body],
  );
}
let tripId = null;
let current = page;
try {
  await page.goto(`${base}/app/`);
  await page.waitForLoadState("networkidle");
  if (!atProvider(new URL(page.url()))) await page.getByRole("link", { name: "Sign in" }).click();
  await page.waitForURL(atProvider);
  await signInAtProvider();
  await page.waitForURL(/\/app\//);
  const signedInAt = Date.now(); // the callback stamped the session just before
  const notice = page.getByRole("button", { name: "I understand" });
  await notice.waitFor({ timeout: 10000 }).then(() => notice.click(), () => {});
  // Headless Chrome gets the mobile shell (its Me tab has the layout switch); the desktop one
  // has the Review link used below.
  await page.getByRole("navigation", { name: "Tabs" }).getByRole("link", { name: "Me" }).click();
  await page.getByLabel("Layout").selectOption("desktop");
  // Vehicles makes no API request yet; opening Trips from it does.
  await page.goto(`${base}/app/vehicles?e2e=recheck`);
  await page.getByRole("link", { name: "Trips" }).first().waitFor();
  const logins = [];
  page.on("request", (r) => {
    const u = new URL(r.url());
    if (u.pathname === "/auth/login") logins.push(u.searchParams.get("next"));
  });

  // 1. Due, within the grace (D-122): a save lands and starts nothing.
  await page.waitForTimeout(Math.max(0, signedInAt + (recheck + 2) * 1000 - Date.now()));
  if (Date.now() - signedInAt > (2 * recheck - 2) * 1000) throw new Error("setup took longer than the grace");
  const savedValue = Date.now();
  const saved = await page.evaluate(async (value) => {
    const csrf = document.cookie.split("; ").find((c) => c.startsWith("csrftoken="))?.slice(10) ?? "";
    const response = await fetch("/api/v1/preferences/e2e_recheck", {
      method: "PUT",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": decodeURIComponent(csrf) },
      body: JSON.stringify({ value }),
    });
    return response.status;
  }, savedValue);
  if (saved !== 200) throw new Error(`a save after the check fell due answered ${saved}, not 200`);
  if (logins.length !== 0 || atProvider(new URL(page.url()))) throw new Error("the save started a sign-in");

  // The next read is refused and the SPA goes straight to the provider.
  const sawSignInScreen = page.getByRole("link", { name: "Sign in" }).waitFor({ timeout: 15000 }).then(() => true, () => false);
  await page.getByRole("link", { name: "Trips" }).first().click().catch(() => {});
  await page.waitForURL(atProvider, { timeout: 15000 });
  if (logins.length !== 1 || logins[0] !== "/app/trips") throw new Error(`sign-in redirects: ${JSON.stringify(logins)}`);
  await signInAtProvider();
  await page.waitForURL(/\/app\//);
  const back = new URL(page.url());
  if (back.pathname !== "/app/trips") throw new Error(`came back to ${back.pathname}${back.search}, not /app/trips`);
  if (await sawSignInScreen) throw new Error("the Sign in screen showed before the automatic redirect");
  await page.getByRole("link", { name: "New trip" }).first().waitFor();
  const kept = await page.evaluate(() => fetch("/api/v1/preferences").then((r) => r.json()));
  if (kept.e2e_recheck !== savedValue) throw new Error(`the save is not there: ${JSON.stringify(kept.e2e_recheck)}`);
  await page.screenshot({ path: "out/recheck-back.png" });

  // 2. Due again within a minute of the first redirect: the guard keeps the Sign in screen.
  await page.waitForTimeout((recheck + 3) * 1000);
  await page.reload();
  await page.getByRole("link", { name: "Sign in" }).waitFor({ timeout: 15000 });
  if (logins.length !== 1) throw new Error(`redirected again within a minute: ${JSON.stringify(logins)}`);
  if (atProvider(new URL(page.url()))) throw new Error("redirected again within a minute");
  await page.screenshot({ path: "out/recheck-guard.png" });

  // 3. A new tab (no guard yet): sign in, add a stop to a fresh trip, and let the check fall due.
  const tabB = await context.newPage();
  current = tabB;
  const loginsB = trackLogins(tabB);
  await tabB.goto(`${base}/app/`);
  const signInLink = tabB.getByRole("link", { name: "Sign in" });
  await Promise.race([
    tabB.waitForURL(atProvider, { timeout: 15000 }).catch(() => {}),
    signInLink.waitFor({ timeout: 15000 }).catch(() => {}),
  ]);
  if (!atProvider(new URL(tabB.url()))) await signInLink.click();
  await tabB.waitForURL(atProvider);
  await signInAtProvider(tabB);
  await tabB.waitForURL(/\/app\//);
  const signedInB = Date.now();
  const created = await api(tabB, "POST", "/api/v1/trips", { title: "E2E recheck trip", start_date: "2001-02-03", end_date: "2001-02-04", purpose_id: null, notes: "" });
  if (created.status !== 201) throw new Error(`creating the trip answered ${created.status}`);
  tripId = created.body.id;
  const editPath = `/app/trips/${tripId}/edit`;
  await tabB.goto(`${base}${editPath}`);
  await tabB.getByRole("button", { name: "Add stop" }).click();
  const stopForm = tabB.getByRole("form", { name: "New stop" });
  await stopForm.getByLabel("Place name").fill("E2E Recheck Stop");
  await stopForm.getByLabel("Coordinates for the new stop").fill("38.1, -97.1");
  await stopForm.getByRole("button", { name: "Use" }).click();
  await tabB.waitForTimeout(Math.max(0, signedInB + (recheck + 2) * 1000 - Date.now()));
  if (Date.now() - signedInB > (2 * recheck - 4) * 1000) throw new Error("step 3 setup took longer than the grace");
  const loginsBefore = loginsB.length;
  // A place search while typing: its read is refused, and the redirect waits for the form.
  await stopForm.getByLabel("City for the new stop").pressSequentially("Wich", { delay: 50 });
  const held = tabB.getByTestId("recheck-notice");
  await held.waitFor({ timeout: 10000 });
  if (!(await held.innerText()).includes("Save or discard")) throw new Error(`held notice: ${await held.innerText()}`);
  await tabB.waitForTimeout(1000);
  if (loginsB.length !== loginsBefore || atProvider(new URL(tabB.url()))) throw new Error("a read during the edit sent the tab to sign-in");
  if ((await stopForm.getByLabel("Place name").inputValue()) !== "E2E Recheck Stop") throw new Error("the stop's name was lost");
  await tabB.screenshot({ path: "out/recheck-held.png" });
  await stopForm.getByLabel("City for the new stop").fill("");
  await stopForm.getByRole("button", { name: "Add stop" }).click();
  await tabB.waitForURL(atProvider, { timeout: 15000 });
  if (loginsB.at(-1) !== editPath) throw new Error(`the held redirect went to ${JSON.stringify(loginsB)}`);
  await signInAtProvider(tabB);
  await tabB.waitForURL(/\/app\//);
  const signedInB2 = Date.now();
  if (new URL(tabB.url()).pathname !== editPath) throw new Error(`came back to ${tabB.url()}`);
  const afterB = await api(tabB, "GET", `/api/v1/trips/${tripId}`);
  if (!afterB.body?.stops?.some((st) => st.place.name === "E2E Recheck Stop")) throw new Error("the held stop wasn't saved");

  // 4. Another tab, past the grace: a save is refused, the input stays, a new-tab sign-in fixes it.
  const tabC = await context.newPage();
  current = tabC;
  const loginsC = trackLogins(tabC);
  await tabC.goto(`${base}${editPath}`);
  const title = tabC.getByLabel("Title");
  await title.waitFor();
  await title.fill("E2E recheck renamed");
  await tabC.waitForTimeout(Math.max(0, signedInB2 + (2 * recheck + 2) * 1000 - Date.now()));
  await tabC.getByRole("button", { name: "Save", exact: true }).click();
  const ended = tabC.getByRole("alert").filter({ hasText: "wasn't saved" });
  await ended.waitFor({ timeout: 10000 });
  await tabC.waitForTimeout(1000);
  if (loginsC.length !== 0 || atProvider(new URL(tabC.url()))) throw new Error("the refused save sent the tab to sign-in");
  if ((await title.inputValue()) !== "E2E recheck renamed") throw new Error("the title was lost");
  await tabC.screenshot({ path: "out/recheck-ended.png" });
  const [popup] = await Promise.all([
    context.waitForEvent("page"),
    tabC.getByRole("link", { name: "Sign in again in a new tab" }).click(),
  ]);
  await popup.waitForURL(atProvider, { timeout: 15000 });
  await signInAtProvider(popup);
  await popup.waitForURL(/\/app\//);
  await popup.close();
  await tabC.getByRole("button", { name: "Save", exact: true }).click();
  await tabC.getByText(/^Saved at/).waitFor({ timeout: 10000 });
  if (await tabC.getByTestId("recheck-notice").count()) throw new Error("the notice stayed after the save");
  await tabC.waitForTimeout(1000);
  if (loginsC.length !== 0 || atProvider(new URL(tabC.url()))) throw new Error("a redirect followed the save");
  const afterC = await api(tabC, "GET", `/api/v1/trips/${tripId}`);
  if (afterC.body?.title !== "E2E recheck renamed") throw new Error(`the title is ${JSON.stringify(afterC.body?.title)}`);
  const removed = await api(tabC, "DELETE", `/api/v1/trips/${tripId}`);
  if (removed.status !== 204) throw new Error(`deleting the trip answered ${removed.status}`);
  tripId = null;
} catch (e) {
  await current.screenshot({ path: "out/recheck-failure.png" }).catch(() => {});
  console.log(JSON.stringify({ ok: false, failedAt: current.url(), tripLeft: tripId, body: (await current.locator("body").innerText().catch(() => "")).slice(0, 300), error: String(e).slice(0, 300) }));
  await browser.close();
  process.exit(1);
}
console.log(JSON.stringify({ ok: true }));
await browser.close();
