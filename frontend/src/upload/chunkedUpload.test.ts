import { sha256 } from "@noble/hashes/sha2.js";
import { bytesToHex } from "@noble/hashes/utils.js";
import { PhotoRefused, uploadFile, uploadPhoto } from "./chunkedUpload";

type Call = { index: number; size: number; sha: string | null };

/** A tiny in-memory upload server with failure injection. */
function fakeServer(total: number, opts: { failOnce?: number; conflictAt?: number } = {}) {
  const chunk = 4;
  let received = 0;
  let next = 0;
  let failed = false;
  let conflicted = false;
  const calls: Call[] = [];
  const session = () => ({
    id: "u1",
    filename: "Timeline.json",
    kind: "google_timeline",
    total_size: total,
    chunk_size: chunk,
    received_bytes: received,
    next_index: next,
    status: "open",
    import_batch_id: null,
  });
  const json = (body: unknown, status = 200) =>
    new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname;
    const method = init?.method ?? "GET";
    if (method === "POST" && path === "/api/v1/uploads") return json(session(), 201);
    if (method === "GET" && path === "/api/v1/uploads/u1") return json(session());
    if (method === "POST" && path.endsWith("/complete")) {
      return json(
        {
          id: 9,
          kind: "google_timeline",
          status: "queued",
          summary: {},
          error: "",
          original_name: null,
          size_bytes: null,
          created_at: "",
          finished_at: null,
        },
        202,
      );
    }
    const match = path.match(/chunks\/(\d+)$/);
    if (method === "PUT" && match) {
      const index = Number(match[1]);
      const body = new Uint8Array(init?.body as ArrayBuffer);
      const sha = new Headers(init?.headers).get("X-Chunk-SHA256");
      calls.push({ index, size: body.length, sha });
      if (opts.failOnce === index && !failed) {
        failed = true;
        return json({ detail: "boom" }, 502);
      }
      if (opts.conflictAt === index && !conflicted) {
        conflicted = true; // pretend this chunk already arrived (e.g. from another tab)
        received += body.length;
        next += 1;
        return json({ detail: `expected chunk ${next}` }, 409);
      }
      if (sha !== bytesToHex(sha256(body))) return json({ detail: "checksum" }, 422);
      received += body.length;
      next += 1;
      return json(session());
    }
    return json({}, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls };
}

function file(text: string) {
  return new File([text], "Timeline.json", { type: "application/json" });
}

test("sends fixed-size chunks in order with their checksums", async () => {
  const { calls } = fakeServer(10);
  const progress: number[] = [];
  const batch = await uploadFile(file("0123456789"), "google_timeline", (p) =>
    progress.push(p.sentBytes),
  );
  expect(batch.id).toBe(9);
  expect(calls.map((c) => [c.index, c.size])).toEqual([
    [0, 4],
    [1, 4],
    [2, 2],
  ]);
  expect(progress.at(-1)).toBe(10);
});

test("retries a chunk after a server error", async () => {
  const { calls } = fakeServer(8, { failOnce: 1 });
  await uploadFile(file("abcdefgh"), "google_timeline", () => {}, { retryDelayMs: 0 });
  expect(calls.map((c) => c.index)).toEqual([0, 1, 1]);
});

test("resynchronizes with the server after a conflict", async () => {
  const { calls } = fakeServer(12, { conflictAt: 1 });
  await uploadFile(file("abcdefghijkl"), "google_timeline", () => {}, { retryDelayMs: 0 });
  expect(calls.map((c) => c.index)).toEqual([0, 1, 2]);
});

/** The photo variant (D-220): its own paths, then the worker's result is polled. */
function fakePhotoServer(states: string[], error = "") {
  let received = 0;
  let polls = 0;
  const paths: string[] = [];
  const session = (status: string) => ({
    id: "p1",
    trip_id: 10,
    total_size: 6,
    chunk_size: 4,
    received_bytes: received,
    next_index: received ? Math.ceil(received / 4) : 0,
    status,
    error: status === "failed" ? error : "",
    media_id: status === "done" ? 5 : null,
    created_at: "",
  });
  const json = (body: unknown, status = 200) =>
    new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(String(input), "http://localhost").pathname;
      const method = init?.method ?? "GET";
      paths.push(`${method} ${path}`);
      if (method === "POST" && path === "/api/v1/trips/10/photos/uploads")
        return json(session("open"), 201);
      if (method === "PUT" && path.startsWith("/api/v1/photos/uploads/p1/chunks/")) {
        received += new Uint8Array(init?.body as ArrayBuffer).length;
        return json(session("open"));
      }
      if (method === "POST" && path === "/api/v1/photos/uploads/p1/complete")
        return json(session("processing"), 202);
      if (method === "GET" && path === "/api/v1/photos/uploads/p1")
        return json(session(states[Math.min(polls++, states.length - 1)] ?? "done"));
      return json({}, 404);
    }),
  );
  return paths;
}

test("a photo goes to its trip in chunks, then waits for the worker", async () => {
  const paths = fakePhotoServer(["processing", "done"]);
  const result = await uploadPhoto(new Blob(["abcdef"]), 10, () => {}, { pollMs: 0 });
  expect(result.media_id).toBe(5);
  expect(paths).toEqual([
    "POST /api/v1/trips/10/photos/uploads",
    "PUT /api/v1/photos/uploads/p1/chunks/0",
    "PUT /api/v1/photos/uploads/p1/chunks/1",
    "POST /api/v1/photos/uploads/p1/complete",
    "GET /api/v1/photos/uploads/p1",
    "GET /api/v1/photos/uploads/p1",
  ]);
});

test("a photo the worker refuses throws its reason", async () => {
  fakePhotoServer(["failed"], "the photo has too many pixels");
  await expect(uploadPhoto(new Blob(["abcdef"]), 10, () => {}, { pollMs: 0 })).rejects.toEqual(
    new PhotoRefused("the photo has too many pixels"),
  );
});
