import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { ApiError } from "../api/client";
import { getGetAdminSessionQueryKey, useGetAdminSession } from "../api/generated";

/** The server's refusal of a decision without a fresh sign-in (travel.accounts.admin_api). */
export const REAUTH_DETAIL = "confirm it's you: sign in again first";

export function isReauthError(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    error.status === 403 &&
    (error.body as { detail?: unknown } | undefined)?.detail === REAUTH_DETAIL
  );
}

/** The provider's sign-in page with `prompt=login`, back to this page afterwards (auth.md §7.1). */
export function reauthUrl(path: string = window.location.pathname + window.location.search) {
  return `/auth/reauth?next=${encodeURIComponent(path)}`;
}

/**
 * Whether the Admin signed in recently enough to decide (`REAUTH_MAX_AGE`, 5 minutes). Turns
 * false by itself when the window closes, so buttons don't offer what the server will refuse.
 */
export function useFreshSignIn(): { fresh: boolean; loading: boolean; refresh: () => void } {
  const session = useGetAdminSession();
  const queryClient = useQueryClient();
  const until = session.data?.fresh_until ? Date.parse(session.data.fresh_until) : null;
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (until === null || until <= Date.now()) return;
    const timer = window.setTimeout(() => setNow(Date.now()), until - Date.now() + 50);
    return () => window.clearTimeout(timer);
  }, [until]);
  return {
    fresh: until !== null && until > now,
    loading: session.isPending,
    refresh: () => void queryClient.invalidateQueries({ queryKey: getGetAdminSessionQueryKey() }),
  };
}
