/**
 * Resumable chunked upload (PLAN.md §17, D-65): create a session, send fixed-size chunks in order
 * with their SHA-256, then complete. Network failures are retried; if the server expects a
 * different chunk (e.g. after a reload), the upload resynchronizes from the server's position.
 * SHA-256 comes from @noble/hashes because WebCrypto is unavailable on plain-HTTP pages.
 *
 * Imports and basic photos (D-220) share the protocol; a photo's session lives on its trip, and
 * once complete the worker turns it into a photo, which `uploadPhoto` waits for.
 */
import { sha256 } from "@noble/hashes/sha2.js";
import { bytesToHex } from "@noble/hashes/utils.js";
import { ApiError, apiFetch } from "../api/client";
import {
  completePhotoUpload,
  completeUpload,
  createPhotoUpload,
  createUpload,
  getPhotoUpload,
  getUpload,
  type ImportBatchOut,
  type Kind,
  type PhotoUploadOut,
} from "../api/generated";

export type Progress = { sentBytes: number; totalBytes: number };

type Session = { id: string; chunk_size: number; received_bytes: number; next_index: number };

const MAX_ATTEMPTS = 5;

/** How often `uploadPhoto` asks whether the worker has finished. Page tests shorten it
 * (`photoPolling.ms = 0`): a 1 s poll raced findBy's 1 s window and lost on a busy host
 * (item 43f). */
export const photoPolling = { ms: 1000 };

async function sleep(ms: number) {
  await new Promise((resolve) => setTimeout(resolve, ms));
}

async function putChunk<S>(chunkUrl: string, bytes: Uint8Array): Promise<S> {
  return apiFetch<S>(chunkUrl, {
    method: "PUT",
    body: bytes as BodyInit,
    headers: {
      "Content-Type": "application/octet-stream",
      "X-Chunk-SHA256": bytesToHex(sha256(bytes)),
    },
  });
}

/** Send the file from the server's position to its end; returns the final session. */
async function sendChunks<S extends Session>(
  file: Blob,
  first: S,
  chunkUrl: (session: S) => string,
  refresh: (id: string) => Promise<S>,
  onProgress: (progress: Progress) => void,
  retryDelay: number,
): Promise<S> {
  let session = first;
  onProgress({ sentBytes: session.received_bytes, totalBytes: file.size });
  while (session.received_bytes < file.size) {
    const start = session.received_bytes;
    const bytes = new Uint8Array(await file.slice(start, start + session.chunk_size).arrayBuffer());
    for (let attempt = 1; ; attempt++) {
      try {
        session = await putChunk<S>(chunkUrl(session), bytes);
        break;
      } catch (error) {
        if (error instanceof ApiError && error.status === 409) {
          session = await refresh(session.id); // resynchronize with the server's position
          break;
        }
        const retryable = !(error instanceof ApiError) || error.status >= 500;
        if (!retryable || attempt >= MAX_ATTEMPTS) throw error;
        await sleep(retryDelay * attempt);
      }
    }
    onProgress({ sentBytes: session.received_bytes, totalBytes: file.size });
  }
  return session;
}

export async function uploadFile(
  file: Blob & { name: string; type: string },
  kind: Kind,
  onProgress: (progress: Progress) => void = () => {},
  options: { retryDelayMs?: number } = {},
): Promise<ImportBatchOut> {
  const session = await createUpload({
    filename: file.name,
    size: file.size,
    kind,
    content_type: file.type,
  });
  await sendChunks(
    file,
    session,
    (s) => `/api/v1/uploads/${s.id}/chunks/${s.next_index}`,
    getUpload,
    onProgress,
    options.retryDelayMs ?? 1000,
  );
  return completeUpload(session.id);
}

/** The server refused the photo after receiving it (not an image, too many pixels, limit). */
export class PhotoRefused extends Error {}

/**
 * Upload one photo to a trip and wait until the worker has made it a photo (`status` done).
 * Refusals before sending (size, the per-contributor limit) throw the ApiError.
 */
export async function uploadPhoto(
  file: Blob,
  tripId: number,
  onProgress: (progress: Progress) => void = () => {},
  options: { retryDelayMs?: number; pollMs?: number; maxPolls?: number } = {},
): Promise<PhotoUploadOut> {
  const session = await createPhotoUpload(tripId, { size: file.size });
  await sendChunks(
    file,
    session,
    (s) => `/api/v1/photos/uploads/${s.id}/chunks/${s.next_index}`,
    getPhotoUpload,
    onProgress,
    options.retryDelayMs ?? 1000,
  );
  let state = await completePhotoUpload(session.id);
  const pollMs = options.pollMs ?? photoPolling.ms;
  for (let polls = 0; state.status === "processing"; polls++) {
    if (polls >= (options.maxPolls ?? 180)) throw new PhotoRefused("processing is taking too long");
    await sleep(pollMs);
    state = await getPhotoUpload(session.id);
  }
  if (state.status !== "done") throw new PhotoRefused(state.error || "the photo was refused");
  return state;
}
