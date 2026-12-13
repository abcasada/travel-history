import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "vitest";

// The push handlers live in public/push-sw.js, a classic worker script the generated service
// worker imports (item 37). Load it with a stand-in `self` and test which page a push opens.
const ORIGIN = "https://travel.example.test";
const source = readFileSync(resolve(__dirname, "../../public/push-sw.js"), "utf8");
const fakeSelf = { location: { origin: ORIGIN }, addEventListener: () => {} };
const { appPath } = new Function("self", `${source}\nreturn { appPath };`)(fakeSelf) as {
  appPath: (path: unknown) => string;
};

test("a push opens the app page it names", () => {
  expect(appPath("/app/transfers")).toBe("/app/transfers");
  expect(appPath("/app/trips/3?tab=people")).toBe("/app/trips/3?tab=people");
});

test("anything outside /app/ on this origin opens the app's start page", () => {
  expect(appPath(undefined)).toBe("/app/");
  expect(appPath("/admin/")).toBe("/app/");
  expect(appPath("https://elsewhere.example.test/app/x")).toBe("/app/");
  expect(appPath("//elsewhere.example.test/app/x")).toBe("/app/");
});

test("the path is normalised before it is checked (delta review M-10)", () => {
  expect(appPath("/app/../x")).toBe("/app/");
  expect(appPath("/app/%2e%2e/x")).toBe("/app/");
  expect(appPath("/app/..\\x")).toBe("/app/");
  expect(appPath("/app/trips/../review")).toBe("/app/review");
});
