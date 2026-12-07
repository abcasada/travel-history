/** URL state of the review queue (item 19): `/review?id=12&source=flight_import`. The candidate
 * under the cursor is in the URL, so the map preview (another React tree in the desktop shell)
 * draws the same one and a reload keeps the place. */
export const reviewPath = "/review";

/** Candidate sources the queue can be narrowed to (the flights page links to flight_import). */
export const SOURCE_LABELS: Record<string, string> = {
  detected: "Found in your location history",
  flight_import: "Grouped from imported flights",
  merged: "Merged by you",
};

export type ReviewState = { id: number | null; source: string | null };

export function readReview(params: URLSearchParams): ReviewState {
  const id = Number(params.get("id"));
  const source = params.get("source");
  return {
    id: Number.isInteger(id) && id > 0 ? id : null,
    source: source && /^[a-z_]{1,40}$/.test(source) ? source : null,
  };
}

/** The same URL with another candidate under the cursor (null drops it). */
export function withCandidate(params: URLSearchParams, id: number | null): URLSearchParams {
  const next = new URLSearchParams(params);
  if (id === null) next.delete("id");
  else next.set("id", String(id));
  return next;
}

export function reviewUrl(state: Partial<ReviewState> = {}): string {
  const params = new URLSearchParams();
  if (state.source) params.set("source", state.source);
  if (state.id) params.set("id", String(state.id));
  const query = params.toString();
  return query ? `${reviewPath}?${query}` : reviewPath;
}

/** The list request for a URL state: every candidate (up to the API's 500), or one source. */
export function listParams(state: ReviewState) {
  return state.source ? { limit: 500, source: [state.source] } : { limit: 500 };
}

/** A review flag opened on /review (item 43g): `?flag=` one flag, `?trip=` a trip's flags (the
 * trip page links there). */
export function flagUrl(flagId: number): string {
  return `${reviewPath}?flag=${flagId}`;
}

export function tripFlagsUrl(tripId: number): string {
  return `${reviewPath}?trip=${tripId}`;
}

export function openFlags(params: URLSearchParams): { flag: number | null; trip: number | null } {
  const read = (name: string) => {
    const value = Number(params.get(name));
    return Number.isInteger(value) && value > 0 ? value : null;
  };
  return { flag: read("flag"), trip: read("trip") };
}
