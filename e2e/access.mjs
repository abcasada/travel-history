// Request access (work-order item 36, auth.md §7.3), on the dev stack: a SYNTHETIC visitor asks
// to join on the public form; dev-admin gets the Mailpit email, signs in again at the mock
// provider (prompt=login) and approves; the provisioner stub's record shows on the request and
// the visitor gets the approval email. ./dev e2e runs it after smoke.mjs, once dev-admin is an
// Admin; `./dev manage e2e_cleanup` removes the request and its audit rows afterwards.
import { chromium } from "playwright-core";
import { firstLogin } from "./firstlogin.mjs";

const base = process.argv[2]; // the SPA (Vite) origin
const cdpPort = process.env.CDP_PORT || "9222";
const oidcPort = process.env.OIDC_PORT || "8781";
// The public pages are Django's own (Vite proxies only /api and /auth).
const web = new URL(base);
web.port = process.env.WEB_PORT || "8780";
const mailpit = `${web.protocol}//${web.hostname}:${process.env.MAIL_PORT || "8782"}`;
const origin = web.origin;

const browser = await chromium.connectOverCDP(`http://127.0.0.1:${cdpPort}`);
const log = [];
const stamp = Date.now();
const visitorEmail = `e2e-request-${stamp}@example.test`;
const visitorName = `E2E Synthetic Cousin ${stamp}`;
const until = async (fetchValue, ms, what) => {
  const deadline = Date.now() + ms;
  for (;;) {
    const value = await fetchValue();
    if (value) return value;
    if (Date.now() > deadline) throw new Error(`timed out after ${ms} ms waiting for ${what}`);
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
};
// Mailpit's API: the newest message to an address with a subject, and its text.
async function mail(to, subject) {
  const query = encodeURIComponent(`to:"${to}" subject:"${subject}"`);
  const found = await (await fetch(`${mailpit}/api/v1/search?query=${query}`)).json();
  const id = found.messages?.[0]?.ID;
  if (!id) return null;
  return (await fetch(`${mailpit}/api/v1/message/${id}`)).json();
}

const visitorContext = await browser.newContext({ viewport: { width: 1000, height: 800 } });
const v = await visitorContext.newPage();
const adminContext = await browser.newContext({ viewport: { width: 1400, height: 850 } });
const a = await adminContext.newPage();
for (const p of [v, a]) {
  p.on("console", (m) => { if (m.type() === "error") log.push(m.text()); });
}
let requestId;
try {
  // 1. The visitor: landing page → form → the generic thanks.
  await v.goto(`${origin}/`);
  await v.getByRole("link", { name: "Request access" }).click();
  await v.getByRole("heading", { name: "Request access" }).waitFor();
  await v.getByLabel("Name").fill(visitorName);
  await v.getByLabel("Email").fill(visitorEmail);
  await v.getByLabel("Relationship").fill("cousin (SYNTHETIC)");
  await v.getByLabel("Note (optional)").fill("SYNTHETIC e2e request");
  // Turnstile's test site key passes by itself once Cloudflare's widget has loaded; without a
  // connection to Cloudflare, put the dummy token the test keys expect in its place.
  const token = v.locator('input[name="cf-turnstile-response"]');
  const solved = await v
    .waitForFunction(() => document.querySelector('input[name="cf-turnstile-response"]')?.value, null, { timeout: 15000 })
    .then(() => true, () => false);
  if (!solved) {
    await v.evaluate(() => {
      const form = document.querySelector('form[action="/request-access"]');
      let input = form.querySelector('input[name="cf-turnstile-response"]');
      if (!input) {
        input = document.createElement("input");
        input.type = "hidden";
        input.name = "cf-turnstile-response";
        form.append(input);
      }
      input.value = "XXXX.DUMMY.TOKEN.XXXX";
    });
  }
  log.push(`turnstile widget ${solved ? "solved" : "not loaded (dummy token)"}; ${await token.count()} field(s)`);
  await v.getByRole("button", { name: "Send request" }).click();
  await v.getByRole("heading", { name: "Thanks" }).waitFor({ timeout: 15000 });
  await v.screenshot({ path: "out/request-access-thanks.png" });

  // 2. The Admin's email: a link to the request, nothing about who asked.
  const notice = await until(
    () => mail("dev-admin@example.test", "a new request to join"),
    60000,
    "the Admin's email in Mailpit",
  );
  const link = notice.Text.match(/\/app\/admin\/requests\/(\d+)/);
  if (!link) throw new Error("the Admin's email has no request link");
  if (notice.Text.includes(visitorName) || notice.Text.includes(visitorEmail)) {
    throw new Error("the Admin's email carries the request's content");
  }
  requestId = Number(link[1]);

  // 3. dev-admin opens it (sign-in), then signs in again with prompt=login and approves.
  const requestPath = `/app/admin/requests/${requestId}`;
  await a.goto(`${base}${requestPath}`);
  await a.waitForLoadState("networkidle");
  if (!a.url().includes(`:${oidcPort}`)) await a.getByRole("link", { name: "Sign in" }).click();
  await a.waitForURL((u) => u.port === oidcPort);
  await a.locator("input[name=username]").fill("dev-admin");
  await a.locator("input[type=submit]").click();
  await a.waitForURL(/\/app\/admin\/requests\//);
  await firstLogin(a);
  await a.getByRole("heading", { name: `Request from ${visitorName}` }).waitFor({ timeout: 20000 });
  await a.goto(`${base}/auth/reauth?next=${encodeURIComponent(requestPath)}`);
  await a.waitForURL((u) => u.port === oidcPort);
  const asked = new URL(a.url()).searchParams;
  if (asked.get("prompt") !== "login" || asked.get("max_age") !== "0") {
    throw new Error(`re-auth didn't force a login: ${a.url()}`);
  }
  await a.locator("input[name=username]").fill("dev-admin");
  await a.locator("input[type=submit]").click();
  await a.waitForURL(/\/app\/admin\/requests\//);
  await a.getByRole("button", { name: "Approve" }).click();
  await a.getByText(/^Approved by Dev Admin/).waitFor({ timeout: 20000 });
  await a.getByText(`the provisioner stub recorded the call (stub-${requestId})`, { exact: false }).waitFor();
  await a.screenshot({ path: "out/request-approved.png" });

  // 4. The stub's record through the API, and the visitor's email.
  const csrf = (await adminContext.cookies()).find((c) => c.name === "csrftoken")?.value ?? "";
  const row = await (
    await a.request.get(`${base}/api/v1/admin/access-requests/${requestId}`, { headers: { "X-CSRFToken": csrf } })
  ).json();
  if (row.provisioner !== "stub" || row.idp_reference !== `stub-${requestId}` || row.status !== "approved") {
    throw new Error(`unexpected request after approval: ${JSON.stringify(row).slice(0, 200)}`);
  }
  const approval = await until(() => mail(visitorEmail, "you're in"), 60000, "the approval email");
  if (!approval.Text.includes(origin)) throw new Error("the approval email has no sign-in link");
} catch (e) {
  await v.screenshot({ path: "out/access-failure-visitor.png" }).catch(() => {});
  await a.screenshot({ path: "out/access-failure-admin.png" }).catch(() => {});
  console.log(JSON.stringify({ failedAt: a.url(), visitorAt: v.url(), log, error: String(e).slice(0, 400) }));
  await browser.close();
  process.exit(1);
}
const benign = [/status of 401/, /Cross-Origin-Opener-Policy/, /challenges\.cloudflare\.com/];
console.log(JSON.stringify({ ok: true, requestId, notes: log.filter((l) => !benign.some((b) => b.test(l))) }));
await browser.close();
