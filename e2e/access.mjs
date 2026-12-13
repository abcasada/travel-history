// Request access (work-order item 36, auth.md §7.3), on the dev stack: a SYNTHETIC visitor asks
// to join on the public form; dev-admin gets the Mailpit email, signs in again at the mock
// provider (prompt=login) and approves; the provisioner stub's record shows on the request and
// the visitor gets the approval email. ./dev e2e runs it after smoke.mjs, once dev-admin is an
// Admin; `./dev manage e2e_cleanup` removes the request and its audit rows afterwards.
// Then a personal invite (item 37): dev-admin makes a SYNTHETIC invite link on the admin page,
// the visitor opens it, finds the form filled in (the address fixed) and accepts; the worker
// approves the request as dev-admin (`decision_source` invite). e2e_cleanup removes the invite.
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
let inviteRequestId;
// The Turnstile widget's test key passes by itself once Cloudflare's script has loaded; without
// a connection to Cloudflare, put the dummy token the test keys expect in its place.
async function passTurnstile(page, formSelector) {
  const solved = await page
    .waitForFunction(() => document.querySelector('input[name="cf-turnstile-response"]')?.value, null, { timeout: 15000 })
    .then(() => true, () => false);
  if (!solved) {
    await page.evaluate((selector) => {
      const form = document.querySelector(selector);
      let input = form.querySelector('input[name="cf-turnstile-response"]');
      if (!input) {
        input = document.createElement("input");
        input.type = "hidden";
        input.name = "cf-turnstile-response";
        form.append(input);
      }
      input.value = "XXXX.DUMMY.TOKEN.XXXX";
    }, formSelector);
  }
  return solved;
}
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

  // 5. A personal invite: dev-admin (signed in again moments ago) makes a link on the admin page.
  const inviteeName = `E2E Synthetic Invitee ${stamp}`;
  const inviteeEmail = `e2e-request-invite-${stamp}@example.test`;
  await a.goto(`${base}/app/admin`);
  const inviteForm = a.getByRole("form", { name: "New invite link" });
  await inviteForm.getByLabel("Their name").fill(inviteeName);
  await inviteForm.getByLabel("Their email (optional)").fill(inviteeEmail);
  await inviteForm.getByLabel("How they know the family (optional)").fill("cousin (SYNTHETIC)");
  await inviteForm.getByRole("button", { name: "Make a link" }).click();
  const shown = a.getByRole("region", { name: "The new invite link" });
  await shown.getByAltText("Invite QR code").waitFor({ timeout: 15000 });
  const inviteUrl = await shown.getByLabel("Invite link").inputValue();
  const invitePath = new URL(inviteUrl).pathname;
  if (!/^\/invite\/inv_[A-Za-z0-9_-]{20,}$/.test(invitePath)) throw new Error(`odd invite link ${inviteUrl}`);
  await a.screenshot({ path: "out/invite-created.png" });

  // 6. The visitor opens it: the form is filled in and the address can't be changed.
  await v.goto(`${origin}${invitePath}`);
  await v.getByRole("heading", { name: "You're invited" }).waitFor();
  if ((await v.getByLabel("Name").inputValue()) !== inviteeName) throw new Error("the name isn't filled in");
  const email = v.getByLabel("Email");
  if ((await email.inputValue()) !== inviteeEmail || !(await email.isDisabled())) {
    throw new Error("the invite's address isn't filled in and fixed");
  }
  await v.screenshot({ path: "out/invite-form.png" });
  log.push(`invite turnstile ${(await passTurnstile(v, `form[action="${invitePath}"]`)) ? "solved" : "dummy token"}`);
  await v.getByRole("button", { name: "Accept the invitation" }).click();
  await v.getByRole("heading", { name: "Thanks" }).waitFor({ timeout: 15000 });
  // Used once: the link now says so.
  await v.goto(`${origin}${invitePath}`);
  await v.getByRole("heading", { name: "This invite link doesn't work any more" }).waitFor();

  // 7. The worker approves it as dev-admin.
  const used = await until(
    async () => {
      const rows = await (await a.request.get(`${base}/api/v1/admin/invites`)).json();
      const row = rows.find((r) => r.name === inviteeName);
      return row?.status === "used" && row.request_id ? row : null;
    },
    30000,
    "the invite marked used",
  );
  inviteRequestId = used.request_id;
  const invited = await until(
    async () => {
      const row = await (await a.request.get(`${base}/api/v1/admin/access-requests/${inviteRequestId}`)).json();
      return row.status === "approved" ? row : null;
    },
    60000,
    "the invited request approved by the worker",
  );
  if (invited.decision_source !== "invite" || invited.email !== inviteeEmail) {
    throw new Error(`unexpected invited request: ${JSON.stringify(invited).slice(0, 200)}`);
  }
} catch (e) {
  await v.screenshot({ path: "out/access-failure-visitor.png" }).catch(() => {});
  await a.screenshot({ path: "out/access-failure-admin.png" }).catch(() => {});
  console.log(JSON.stringify({ failedAt: a.url(), visitorAt: v.url(), log, error: String(e).slice(0, 400) }));
  await browser.close();
  process.exit(1);
}
const benign = [/status of 401/, /Cross-Origin-Opener-Policy/, /challenges\.cloudflare\.com/];
console.log(JSON.stringify({ ok: true, requestId, inviteRequestId, notes: log.filter((l) => !benign.some((b) => b.test(l))) }));
await browser.close();
