// The self-hosted basemap in the browser (item 46c, D-480): `./dev e2e --basemap`, on a stack
// whose .env sets TRAVEL_BASEMAP=on and whose var/bulk/reference/basemap holds archives
// (`./dev basemap fetch kansas`, `./dev basemap fetch world`). Signs in as dev-member and checks
// that zooming into the extract draws it without a single request to a third party: tiles come
// by byte range from the app's own origin (206), glyphs and sprites from the same place.
// Screenshots: out/basemap-world.png, out/basemap-region.png.
import { chromium } from "playwright-core";
import { firstLogin } from "./firstlogin.mjs";
const base = process.argv[2];
const cdpPort = process.env.CDP_PORT || "9222";
const oidcPort = process.env.OIDC_PORT || "8781";
const browser = await chromium.connectOverCDP(`http://127.0.0.1:${cdpPort}`);
const context = await browser.newContext({ viewport: { width: 1400, height: 850 } });
const page = await context.newPage();
const own = new URL(base).origin;
const outside = [];
let watching = false; // the provider's sign-in page (and its fonts) is not the map's business
const tileRanges = [];
const assets = new Set();
page.on("request", (r) => {
  const url = new URL(r.url());
  if (url.protocol === "data:" || url.protocol === "blob:") return;
  if (watching && url.origin !== own) outside.push(r.url().slice(0, 140));
});
page.on("response", (r) => {
  const url = new URL(r.url());
  if (url.origin !== own) return;
  if (/^\/basemap\/(region|world)\.pmtiles$/.test(url.pathname) && r.request().headers().range) {
    tileRanges.push([url.pathname, r.status(), r.headers()["content-range"] ?? ""]);
  } else if (url.pathname.startsWith("/basemap/")) {
    assets.add(`${url.pathname.split("/")[2]}:${r.status()}`);
  }
});
const consoleErrors = [];
page.on("console", (m) => {
  if (m.type() === "error") consoleErrors.push(m.text());
});
try {
  await page.goto(`${base}/app/`);
  await page.waitForLoadState("networkidle");
  if (!page.url().includes(`:${oidcPort}`)) await page.getByRole("link", { name: "Sign in" }).click();
  await page.waitForURL((u) => u.port === oidcPort);
  await page.locator("input[name=username]").fill("dev-member");
  await page.locator("input[type=submit]").click();
  await page.waitForURL(/\/app\//);
  await firstLogin(page);
  await page.getByRole("navigation", { name: "Tabs" }).getByRole("link", { name: "Me" }).click();
  await page.getByLabel("Layout").selectOption("desktop");
  watching = true;
  await page.getByRole("link", { name: "Map", exact: true }).click();
  await page.locator("canvas.maplibregl-canvas").waitFor({ timeout: 20000 });
  const me = await page.evaluate(async () => (await fetch("/api/v1/me", { credentials: "same-origin" })).json());
  if (!me.basemap) throw new Error("GET /me has no basemap block: set TRAVEL_BASEMAP=on and fetch the archives first");
  await page.waitForTimeout(4000);
  await page.screenshot({ path: "out/basemap-world.png" });
  // Zoom into the extract (the initial view's centre lies in Kansas) with the keyboard.
  await page.locator("canvas.maplibregl-canvas").click({ position: { x: 700, y: 425 } });
  for (let i = 0; i < 8; i++) {
    await page.keyboard.press("=");
    await page.waitForTimeout(500);
  }
  await page.waitForTimeout(5000);
  await page.screenshot({ path: "out/basemap-region.png" });
  // Where the extract ends the map falls back to the hosted style (D-480): zoom out to the
  // split zoom and drag the view east, out of Kansas. Only now may a third party be asked.
  const insideProblems = outside.length;
  const outsideBefore = outside.slice();
  for (let i = 0; i < 4; i++) {
    await page.keyboard.press("-");
    await page.waitForTimeout(400);
  }
  await page.waitForTimeout(2000);
  for (let i = 0; i < 4; i++) {
    await page.mouse.move(1300, 425);
    await page.mouse.down();
    await page.mouse.move(500, 425, { steps: 20 });
    await page.mouse.up();
    await page.waitForTimeout(500);
  }
  await page.waitForTimeout(6000);
  await page.screenshot({ path: "out/basemap-fallback.png" });
  const fellBack = outside.slice(outsideBefore.length).some((u) => u.startsWith("https://tiles.openfreemap.org/"));
  const regionRanges = tileRanges.filter(([path]) => path.endsWith("region.pmtiles"));
  const problems = [];
  if (!tileRanges.some(([path, status, range]) => path.endsWith("world.pmtiles") && status === 206 && range.startsWith("bytes "))) problems.push("no ranged answer from the world archive");
  if (!regionRanges.some(([, status]) => status === 206)) problems.push("no ranged answer from the region archive");
  if (!tileRanges.every(([, status]) => status === 206 || status === 200)) problems.push(`tile statuses ${JSON.stringify(tileRanges.filter(([, s]) => s >= 400))}`);
  if (![...assets].some((a) => a.startsWith("fonts:200"))) problems.push(`no glyph answered 200 (${[...assets]})`);
  if (![...assets].some((a) => a.startsWith("sprites:200"))) problems.push(`no sprite answered 200 (${[...assets]})`);
  if ([...assets].some((a) => /:(4|5)\d\d$/.test(a))) problems.push(`failed asset requests ${[...assets].filter((a) => /:(4|5)\d\d$/.test(a))}`);
  if (insideProblems) problems.push(`requests to a third party inside the extract: ${outsideBefore.join(", ")}`);
  if (!fellBack) problems.push("leaving the extract didn't fall back to the hosted style");
  const errors = consoleErrors.filter((e) => !/Failed to load resource/.test(e) || /basemap/.test(e));
  if (errors.length) problems.push(`console errors: ${errors.slice(0, 3).join(" | ")}`);
  console.log(JSON.stringify({ ok: problems.length === 0, problems, tileRequests: tileRanges.length, regionRequests: regionRanges.length, assets: [...assets] }));
  process.exitCode = problems.length ? 1 : 0;
} catch (e) {
  await page.screenshot({ path: "out/basemap-failure.png" }).catch(() => {});
  console.log(JSON.stringify({ ok: false, error: String(e), outside, consoleErrors: consoleErrors.slice(0, 5) }));
  process.exitCode = 1;
} finally {
  await context.close();
  await browser.close();
}
