// After signing in: the honesty notice, then the first-login welcome (item 36), each only for
// an account that hasn't seen it in this database. Waits less for the welcome when the notice
// wasn't shown (an account from an earlier run has normally seen both).
export async function firstLogin(page) {
  const notice = page.getByRole("button", { name: "I understand" });
  const start = page.getByRole("button", { name: "Start", exact: true });
  const shown = await notice.waitFor({ timeout: 10000 }).then(() => true, () => false);
  if (shown) await notice.click();
  await start.waitFor({ timeout: shown ? 10000 : 1500 }).then(() => start.click(), () => {});
}
