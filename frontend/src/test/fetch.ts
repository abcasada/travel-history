import { vi } from "vitest";
import { RECHECK_DETAIL } from "../auth/recheck";

/** `body` may be a function of the request URL (answers that depend on the query string). */
export type Route = { method?: string; path: string; status?: number; body?: unknown };

/** Stub fetch with a small route table; returns the mock to inspect calls. */
export function stubFetch(routes: Route[]) {
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const method = (init?.method ?? "GET").toUpperCase();
    const route = routes.find(
      (r) => r.path === url.pathname && (r.method ?? "GET").toUpperCase() === method,
    );
    if (!route) return new Response("{}", { status: 404 });
    // A 204 response may not have a body at all, not even an empty one.
    const empty = route.status === 204 ? null : "";
    const body = typeof route.body === "function" ? route.body(url.href) : route.body;
    return new Response(body === undefined ? empty : JSON.stringify(body), {
      status: route.status ?? 200,
      headers: { "Content-Type": "application/json" },
    });
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

export const ME = {
  id: 1,
  email: "member@example.test",
  display_name: "Synthetic Member",
  role: "member",
  person_id: null,
  privacy_notice_ack_at: "2026-10-20T00:00:00Z",
  onboarding_done_at: "2026-10-20T00:00:00Z",
  person_name: null,
};

/**
 * The hourly re-check fell due (D-122): from now on reads get its 401 and writes still reach
 * `inner`, or, `pastGrace`, every request gets the 401. Undo with `vi.stubGlobal("fetch", inner)`
 * (a sign-in in another tab made the session fresh).
 */
export function makeRecheckDue(
  inner: ReturnType<typeof stubFetch>,
  { pastGrace = false }: { pastGrace?: boolean } = {},
) {
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const method = (init?.method ?? "GET").toUpperCase();
    if (pastGrace || !["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
      return new Response(JSON.stringify({ detail: RECHECK_DETAIL }), {
        status: 401,
        headers: { "Content-Type": "application/json" },
      });
    }
    return inner(input, init);
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}
