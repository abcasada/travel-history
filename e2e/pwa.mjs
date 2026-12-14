// PWA check (work-order item 32a, D-130), run by ./dev e2e after the smoke test: a production
// build of the SPA served by Django (WhiteNoise, the login wall, D-107's headers) on the lane's
// loopback port, which headless Chrome treats as a secure context. Checks the manifest and its
// icons, the iOS tags, the service worker's registration and precache, an offline reload (the
// shell with an "offline" screen, not a browser error), recovery when the network returns, the
// install entry, and that after sign-out the shell shows Sign in (the worker passes 401s
// through) with no API response in any cache; and the public trip page's map from the build
// (item 39). Screenshots land in e2e/out/pwa-*.png.
import { chromium } from "playwright-core";
import { firstLogin } from "./firstlogin.mjs";
const base = process.argv[2];
const cdpPort = process.env.CDP_PORT || "9222";
const oidcPort = process.env.OIDC_PORT || "8781";
const problems = [];
const check = (ok, what) => { if (!ok) problems.push(what); };

// The server container was just started: wait for it.
for (let i = 0; ; i++) {
  try { if ((await fetch(`${base}/healthz`)).ok) break; } catch {}
  if (i > 60) throw new Error(`${base} never answered`);
  await new Promise((r) => setTimeout(r, 1000));
}

// Anonymous, as browsers fetch them: the manifest, its icons, the worker and the shell.
const anon = (path) => fetch(`${base}${path}`, { redirect: "manual" });
const manifestResponse = await anon("/app/manifest.webmanifest");
check(manifestResponse.status === 200, `manifest status ${manifestResponse.status}`);
check(/application\/manifest\+json/.test(manifestResponse.headers.get("content-type") || ""), "manifest content type");
const manifest = await manifestResponse.json();
check(manifest.start_url === "/app/" && manifest.scope === "/app/" && manifest.id === "/app/", "manifest start_url/scope/id");
check(manifest.display === "standalone" && manifest.name && manifest.short_name, "manifest display and names");
check(manifest.theme_color && manifest.background_color, "manifest colours");
check(manifest.icons.some((i) => i.sizes === "192x192") && manifest.icons.some((i) => i.sizes === "512x512"), "192 and 512 icons");
check(manifest.icons.some((i) => i.purpose === "maskable"), "a maskable icon");
for (const icon of manifest.icons) {
  const r = await anon(new URL(icon.src, `${base}/app/`).pathname);
  check(r.status === 200 && r.headers.get("content-type") === "image/png", `icon ${icon.src}: ${r.status}`);
}
for (const path of ["/app/sw.js", "/app/index.html"]) {
  const r = await anon(path);
  check(r.status === 200, `${path} status ${r.status}`);
  check(/script-src 'self'/.test(r.headers.get("content-security-policy") || ""), `${path} has the CSP (D-107)`);
  check(r.headers.get("x-frame-options") === "DENY", `${path} has X-Frame-Options`);
}
// The worker's push handler (item 37): public like sw.js (code only), imported by it.
const pushScript = await anon("/app/push-sw.js");
check(pushScript.status === 200, `/app/push-sw.js status ${pushScript.status}`);
check(/javascript/.test(pushScript.headers.get("content-type") || ""), "push-sw.js content type");
check(/importScripts\([^)]*push-sw\.js/.test(await (await anon("/app/sw.js")).text()), "sw.js imports push-sw.js");
// The login wall still stands for the app's own routes and the API.
check((await anon("/app/trips")).status === 302, "/app/trips redirects anonymous visitors to sign-in");
check((await anon("/api/v1/me")).status === 401, "/api/v1/me refuses anonymous requests");

const browser = await chromium.connectOverCDP(`http://127.0.0.1:${cdpPort}`);
const context = await browser.newContext({ viewport: { width: 420, height: 860 } });
const page = await context.newPage();
const consoleErrors = [];
let offline = false;
page.on("console", (m) => { if (m.type() === "error" && !offline) consoleErrors.push(m.text()); });
try {
  await page.goto(`${base}/app/`);
  await page.waitForURL((u) => u.port === oidcPort);
  await page.locator("input[name=username]").fill("dev-member");
  await page.locator("input[type=submit]").click();
  await page.waitForURL(/\/app\//);
  await firstLogin(page);
  await page.getByRole("link", { name: "History" }).waitFor();

  // iOS and install tags in the shell.
  const head = await page.evaluate(() => ({
    manifest: document.querySelector("link[rel=manifest]")?.getAttribute("href"),
    touchIcon: document.querySelector("link[rel=apple-touch-icon]")?.getAttribute("href"),
    capable: document.querySelector("meta[name=apple-mobile-web-app-capable]")?.getAttribute("content"),
    title: document.querySelector("meta[name=apple-mobile-web-app-title]")?.getAttribute("content"),
    statusBar: document.querySelector("meta[name=apple-mobile-web-app-status-bar-style]")?.getAttribute("content"),
    theme: document.querySelector("meta[name=theme-color]")?.getAttribute("content"),
  }));
  check(head.manifest?.endsWith("manifest.webmanifest"), "manifest link");
  check(head.touchIcon === "/app/icons/apple-touch-icon.png", "apple-touch-icon link");
  check(head.capable === "yes" && head.title && head.statusBar && head.theme, `iOS meta tags ${JSON.stringify(head)}`);

  // The worker registers for /app/ and finishes precaching (it is active only after install).
  const sw = await page.evaluate(async () => {
    const reg = await navigator.serviceWorker.ready;
    const keys = await caches.keys();
    const urls = [];
    for (const key of keys) for (const req of await (await caches.open(key)).keys()) urls.push(new URL(req.url).pathname);
    return { scope: new URL(reg.scope).pathname, script: new URL(reg.active.scriptURL).pathname, urls };
  });
  check(sw.scope === "/app/" && sw.script === "/app/sw.js", `worker scope/script ${JSON.stringify(sw).slice(0, 200)}`);
  check(sw.urls.includes("/app/index.html"), "index.html precached");
  check(sw.urls.some((u) => u.startsWith("/app/assets/") && u.endsWith(".js")), "bundles precached");
  check(!sw.urls.some((u) => u.startsWith("/api/") || u.startsWith("/auth/")), "no API or auth response cached");

  // The install entry: Chromium's prompt event (headless Chrome never fires one by itself).
  await page.evaluate(() => {
    const event = new Event("beforeinstallprompt", { cancelable: true });
    Object.assign(event, { prompt: async () => { window.__installPrompted = true; }, userChoice: Promise.resolve({ outcome: "dismissed" }) });
    window.dispatchEvent(event);
  });
  await page.getByRole("navigation", { name: "Tabs" }).getByRole("link", { name: "Me" }).click();
  await page.getByRole("button", { name: "Install app" }).click();
  check(await page.evaluate(() => window.__installPrompted === true), "Install app shows the browser's prompt");
  // Notifications on this device (item 37): offered where the server has a VAPID key, and the
  // browser asks for permission only after the click (not tested here: it would subscribe at
  // Google's push service).
  const pushConfig = await page.evaluate(async () => (await fetch("/api/v1/push/config")).json());
  const pushButton = page.getByRole("button", { name: "Turn on notifications on this device" });
  if (pushConfig.available) {
    // Headless Chrome may answer "denied" by itself; then the control says notifications are
    // blocked instead of offering them.
    const permission = await page.evaluate(() => Notification.permission);
    if (permission === "denied") await page.getByText(/blocked for this site/).waitFor({ timeout: 10000 });
    else await pushButton.waitFor({ timeout: 10000 });
    check(permission !== "granted", "no permission granted on load");
  } else {
    check((await pushButton.count()) === 0, "no notifications control without a VAPID key");
  }

  // The public trip page's map from the production build (item 39, D-440): a SYNTHETIC trip with
  // a drawn route is shared as a link; a signed-out context sees the map drawn by the bundle
  // from /app/assets/ under the page's strict CSP (scripts from this origin only, no inline
  // script, no eval), with no CSP violation; the trip is deleted.
  {
    const token = (await context.cookies()).find((c) => c.name === "csrftoken")?.value ?? "";
    const api = async (method, path, data) => {
      const r = await page.request.fetch(`${base}${path}`, { method, data, headers: { "X-CSRFToken": token } });
      if (!r.ok()) throw new Error(`${method} ${path}: ${r.status()}`);
      return r.status() === 204 ? null : r.json();
    };
    const trip = await api("POST", "/api/v1/trips", {
      title: `E2E public map ${Date.now()}`, start_date: "1997-06-01", end_date: "1997-06-02",
    });
    const visitorContext = await browser.newContext({ viewport: { width: 900, height: 800 } });
    try {
      const leg = await api("POST", `/api/v1/trips/${trip.id}/legs`, { mode: "drive" });
      const drawn = [[-96.2, 37.69], [-95.9, 37.8], [-95.6, 37.95]];
      await api("POST", `/api/v1/legs/${leg.id}/routes/edited`, {
        pieces: [{ source: "drawn", coordinates: drawn }], waypoints: [drawn[0], drawn.at(-1)],
      });
      const shared = await api("PUT", `/api/v1/trips/${trip.id}/sharing`, { mode: "unlisted" });
      const visitor = await visitorContext.newPage();
      const violations = [];
      visitor.on("console", (m) => { if (/Content Security Policy|Refused to/.test(m.text())) violations.push(m.text()); });
      const response = await visitor.goto(`${base}${shared.path}`);
      check(response.status() === 200, `public page status ${response.status()}`);
      const policy = response.headers()["content-security-policy"] || "";
      check(/script-src 'self'(;|$)/.test(policy) && !/unsafe/.test(policy), `public page CSP: ${policy}`);
      check(/<script type="module" src="\/app\/assets\/publicmap-[^"]+\.js"><\/script>/.test(await response.text()), "the map bundle from /app/assets/");
      await visitor.locator('#public-map[data-state="ready"]').waitFor({ timeout: 30000 });
      check(await visitor.locator("#public-map canvas.maplibregl-canvas").count() === 1, "a map canvas");
      check(await visitor.locator("[data-map-fallback]").isHidden(), "the SVG gives way to the map");
      await visitor.screenshot({ path: "out/pwa-public-map.png" });
      check(!violations.length, `public map CSP violations: ${violations.join(" | ").slice(0, 300)}`);
    } finally {
      await visitorContext.close();
      await api("DELETE", `/api/v1/trips/${trip.id}`).catch((e) => problems.push(String(e)));
    }
  }

  // Offline reload: the shell from the worker with a clear offline screen.
  offline = true;
  await context.setOffline(true);
  const reloaded = await page.reload();
  check(reloaded?.fromServiceWorker(), "offline reload answered by the service worker");
  await page.getByRole("heading", { name: "You're offline" }).waitFor({ timeout: 10000 });
  check((await page.title()) === "Travel History", "offline page is the app shell");
  await page.screenshot({ path: "out/pwa-offline.png" });
  // Back online: the app carries on by itself.
  await context.setOffline(false);
  offline = false;
  await page.getByRole("link", { name: "History" }).waitFor({ timeout: 15000 });

  // Sign out, then open the app again: the worker answers with the shell, the API's 401 reaches
  // it, and nothing of the account is shown.
  await page.getByRole("navigation", { name: "Tabs" }).getByRole("link", { name: "Me" }).click();
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.waitForURL((u) => !u.pathname.startsWith("/app/"), { timeout: 15000 });
  await page.goto(`${base}/app/trips`);
  await page.getByRole("link", { name: "Sign in" }).waitFor({ timeout: 10000 });
  check(!(await page.getByText("Dev Member").count()), "no account data after sign-out");
  await page.screenshot({ path: "out/pwa-signed-out.png" });
  const cached = await page.evaluate(async () => {
    const urls = [];
    for (const key of await caches.keys()) for (const req of await (await caches.open(key)).keys()) urls.push(new URL(req.url).pathname);
    return urls;
  });
  check(!cached.some((u) => !u.startsWith("/app/") || u.startsWith("/app/api")), `only shell files cached: ${cached.filter((u) => !u.startsWith("/app/"))}`);
} catch (e) {
  await page.screenshot({ path: "out/pwa-failure.png" }).catch(() => {});
  problems.push(`${String(e).slice(0, 300)} at ${page.url()}`);
}
// A CSP violation would break the worker or the shell in production.
const csp = consoleErrors.filter((line) => /Content Security Policy|Refused to/.test(line));
check(!csp.length, `CSP violations: ${csp.join(" | ").slice(0, 300)}`);
await context.close();
await browser.close();
console.log(JSON.stringify({ pwa: problems.length ? "failed" : "ok", problems }));
process.exit(problems.length ? 1 : 0);
