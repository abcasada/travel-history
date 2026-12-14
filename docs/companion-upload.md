# Companion app: photo and Timeline uploads

How the Android companion app (phase 9, [android-desktop.md](design/android-desktop.md) §19.1)
or any other client sends photos to a trip, and, if the device was allowed to, Google Timeline
exports to the account's location history. Built in work-order items 32b (D-290), 44b (D-390)
and 44c (D-430). The photo pipeline itself is item 31's (D-220, [photos.md](design/photos.md)
§16.1): the server re-encodes each photo into a clean WebP and keeps nothing of the original.
Timeline uploads go through the same import pipeline as the browser's
([timeline-import.md](design/timeline-import.md)).

## Authentication: an upload token

Each device gets its own **upload token**, made on the web app's **Upload devices** page (account
menu, or the Me tab on a phone; Members and the Admin). The token looks like `upl_` plus 43
characters and is shown once, with:

- `server`: the address to talk to (`https://<host>`; every path below is under
  `<server>/api/v1`);
- `pair_link`: `com.adamcasada.travel:/pair?server=<server>&token=<token>`, also as a QR code,
  for the companion app to open or scan.

Send it on every request:

```
Authorization: Bearer upl_…
```

No cookies, no CSRF token. What the token can do depends on its **scopes**, fixed when it is
made (D-390):

- `photos` (every token): start an upload to a trip its account may add photos to (the trip's
  owner, or a participant; Admin or Member accounts); send chunks to, complete, read the status
  of, and abort **its own** uploads; read its own session (below);
- `trips_read` (tokens made since item 44b): list those trips for the app's picker, by id,
  title and dates only;
- `imports` (only when **Also allow Timeline uploads** is ticked while adding the device, item
  44c, D-430): upload Google Timeline exports and GPX files into the account's location history
  through the import uploads ([below](#timeline-and-gpx-uploads)), and read back **its own**
  uploads and the imports they made. Off by default: it writes to the account's whole location
  history.

Nothing else. Every other endpoint answers 401 to it, including the photo files themselves, the
web app's trip list and the uploads another device or the browser started. It can't read
anything else about trips, nor photos or history (not even with `imports`: no points, segments,
raw files or other imports): a trip it can't add photos to answers 404, the same as a trip that
doesn't exist. The database enforces the same (row-level security gives the token's requests
their own narrow context, in which trip rows are closed: the upload check learns only the trip's
photo limit through one database function, D-410; the picker's list is a view that shows only
those four columns, only to a token with `trips_read`; with `imports`, only the token's own
import uploads and the batches they made open, and the quota check learns one number, the
account's bytes in use, through one database function).

A token made before the trip list existed has `photos` only and gets `403` from the list. The
Upload devices page says so; add the device again for a token with both scopes (a scope is
never added to a token in place: what a paired phone may read is widened only by pairing it
again). The same goes for `imports`: a token without it gets `403` from the import uploads; add
the device again with Timeline uploads allowed.

The server stores only the token's SHA-256 and the first 8 characters for the device list. It
never logs the token. **Revoke** a device on the same page: the token stops working at once
(401), its uploads still receiving chunks are aborted and those waiting for the worker fail; so
do its import uploads still receiving chunks, and its imports not yet started ("the upload
device was revoked before the import started"). An import already running finishes: every byte
arrived while the token was live. Revoking is final; add the device again for a new token.

When the companion signs in through Authentik later (its own OIDC client), its access token will
work on the same endpoints (as `Authorization: Bearer <JWT>`); the upload token stays for devices
without that sign-in.

## The token's session and the trip list

```
GET /api/v1/companion/session
```

`200` while the token is live (`401` once it is revoked, or its account is deactivated or now a
Viewer); it changes nothing, so it is the pairing check:

```json
{"token_prefix": "upl_AbCd", "name": "Phone", "scopes": ["photos", "trips_read", "imports"],
 "photo_limits": {"max_bytes": 41943040, "chunk_bytes": 33554432, "max_pixels": 64000000,
                  "formats": ["jpeg", "png", "webp", "heif"]},
 "import_limits": {"max_bytes": 2147483648, "chunk_bytes": 33554432,
                   "kinds": ["google_timeline", "gpx"]}}
```

`import_limits` is `null` without the `imports` scope.

```
GET /api/v1/companion/trips
```

`200` with the confirmed trips the account may add photos to, trips in progress first (the
server's date, a day either side, so any time zone counts), then the nearest to today in either
direction, at most 50; `403` without `trips_read`:

```json
[{"id": 31, "title": "Lakes", "start_date": "2026-03-08", "end_date": "2026-03-12"}]
```

Dates are the trip's own local dates. Trips not yet confirmed (detected candidates) aren't
listed. A trip past the first 50 can still take photos by its number.

## The flow

`<id>` is the upload's id (a UUID), `<trip>` the trip's number. Sizes are bytes.

1. **Start.**

   ```
   POST /api/v1/trips/<trip>/photos/uploads
   Content-Type: application/json

   {"size": 5123456}
   ```

   `201` with the upload:

   ```json
   {"id": "…", "trip_id": 12, "total_size": 5123456, "chunk_size": 33554432,
    "received_bytes": 0, "next_index": 0, "status": "open", "error": "",
    "media_id": null, "created_at": "…"}
   ```

2. **Send the file in chunks**, in order from index 0. Every chunk is exactly `chunk_size` bytes
   (32 MiB) except the last, which is the rest.

   ```
   PUT /api/v1/photos/uploads/<id>/chunks/<n>
   Content-Type: application/octet-stream
   Content-Length: <bytes in this chunk>
   X-Chunk-SHA256: <hex SHA-256 of this chunk>

   <raw bytes>
   ```

   `200` with the upload (`received_bytes`, `next_index` moved on). Most photos are one chunk.

3. **Complete.**

   ```
   POST /api/v1/photos/uploads/<id>/complete
   ```

   `202` with `status: "processing"`. The worker re-encodes the photo (seconds; one photo at a
   time across the server).

4. **Poll** until it's done:

   ```
   GET /api/v1/photos/uploads/<id>
   ```

   `status` is `processing`, then `done` (with `media_id`: the new photo) or `failed` (with a
   sentence in `error`, for example "this photo couldn't be processed"). Poll every few
   seconds; a finished upload is kept for two days.

To give up on an upload: `DELETE /api/v1/photos/uploads/<id>` (`204`; an upload not open any
more is left as it is).

## Timeline and GPX uploads

With the `imports` scope the token may use the browser's import uploads (D-33), for its own
uploads only. They run exactly as a browser upload does: the worker archives the raw file
(read-only, never deleted, rule 12), recognises identical bytes already uploaded (a `duplicate`
import, D-100), parses it with the same importer, never treats what an export leaves out as a
deletion (rule 6), and flags confirmed trips whose source changed for review. The session, the
import and the archived file record that the companion's token sent it (`uploaded_via`
`companion`, the token on the upload and the import); the browser's **Imports** page lists the
import with the rest.

1. **Start.** `POST /api/v1/uploads` with
   `{"filename": "Timeline.json", "size": <bytes>, "kind": "google_timeline", "content_type": "application/json"}`
   → `201` with the upload (`id`, `chunk_size`, `next_index`, `status` `open`). `kind` is
   `google_timeline` or `gpx` (`422` for anything else: flight files and trip spreadsheets are
   imported from the browser). The Android app sends a file name fixed by kind, never the
   picked file's own name.
2. **Send** each chunk: `PUT /api/v1/uploads/<id>/chunks/<n>` with header `X-Chunk-SHA256`, as
   for photos.
3. **Complete:** `POST /api/v1/uploads/<id>/complete` → `202` with the import (`id`, `status`
   `queued`).
4. **Result:** `GET /api/v1/imports/<import id>` until `status` is `done`, `duplicate`, `failed`
   (with `error`) or `unsupported`. The token sees the status, error and summary counts, not the
   archived file's name or size (`null`). `GET /api/v1/uploads/<id>` names the import too
   (`import_batch_id`).

`DELETE /api/v1/uploads/<id>` aborts an upload still open. Every other import endpoint (the
import list, trip spreadsheet previews, the history map and coverage) answers `401` to the
token. An upload the companion started is sent and completed only by that token: the browser
sees it but gets `409` if it tries to send to it or complete it.

## Retries

The server records how far each upload got, so a retry continues where it stopped:

- **A chunk failed or the connection broke:** `GET` the upload and resume at its `next_index`.
  Sending the last accepted chunk again (same index, same SHA-256) answers `200` and changes
  nothing.
- **`409` on a chunk** ("expected chunk N"): you sent the wrong index. `GET` the upload and
  resume at `next_index`.
- **`409` on complete** ("upload is incomplete"): not every byte arrived; resume as above.
  ("upload is not open": it was completed or aborted already; `GET` it.)
- **`410`** ("this upload is gone"): the server lost the partial file. Start over with a new
  upload.
- **An upload untouched for a day** fails ("the upload stalled"); start over.
- **`429`**: wait the `Retry-After` seconds, then retry the same request.
- **`5xx`** or no answer: retry with backoff; chunks and complete are safe to repeat.

## Limits

| Limit | Value | Answer |
|---|---|---|
| Photo size | `TRAVEL_PHOTO_MAX_BYTES`, 40 MB | `413` at start |
| Chunk size | `chunk_size` in the upload, 32 MiB (under Cloudflare's 100 MB) | `413` (a larger body is refused before it is read) |
| Pixels | `TRAVEL_PHOTO_MAX_PIXELS`, 64 MP | `failed` |
| Photos per contributor per trip | the trip's `photo_limit_per_contributor` (default 10), counting uploads still on their way | `409` at start, or `failed` |
| Requests per token | `UPLOAD_TOKEN_RATE_PER_TOKEN`, 300 a minute | `429` + `Retry-After` |
| Requests per address | `UPLOAD_TOKEN_RATE_PER_IP`, 600 a minute (every upload token together) | `429` + `Retry-After` |
| Live tokens per account | `UPLOAD_TOKEN_MAX_PER_USER`, 10 | `409` when adding a device |
| Import file size | `TRAVEL_UPLOAD_MAX_BYTES`, 2 GiB (`import_limits.max_bytes`) | `413` at start |
| Account storage | `TRAVEL_USER_QUOTA_BYTES`, 20 GiB of raw files and open uploads | `413` at start |

Formats: JPEG, PNG, WebP, HEIC/HEIF. Only the capture time survives the re-encode; location and
every other metadata are dropped.

## Errors

Every error is JSON `{"detail": "<sentence>"}`.

| Status | Meaning |
|---|---|
| `401` | No token, a malformed, unknown or revoked one, an account that is deactivated or now a Viewer, or an endpoint the token can't use |
| `403` | The trip list for a token without `trips_read` (paired before it existed: pair again); the import uploads for a token without `imports` |
| `404` | A trip the token can't add photos to (or that doesn't exist); an upload or import that isn't this token's |
| `409` | Wrong chunk index; complete before every byte; the trip's photo limit; the browser sending to or completing the companion's import upload |
| `410` | The partial file is gone: start over |
| `411` | An unreadable `Content-Length` on a chunk (send one with every chunk; without it the chunk counts as empty and gets `413`) |
| `413` | Photo, import file or chunk too large; more data than the declared size; the account's storage quota |
| `422` | Missing `X-Chunk-SHA256`; checksum mismatch; a short chunk that isn't the last; an empty file; an import kind other than `google_timeline` or `gpx` |
| `429` | Rate limit: wait `Retry-After` seconds |

The upload's `failed` errors come from the worker: not an image or an unsupported format, too
many pixels, the trip's limit reached, "you can no longer add photos to this trip" (the account
was removed from the trip meanwhile), "the upload device was revoked".

## Not yet

- The Android app offers Timeline exports only (the system file picker on the paired screen);
  GPX files from the phone use the same API but have no button yet.
- The trip list is built (item 44b, D-390, above); the Android app still takes a typed number
  as the fallback ([android.md](android.md)).

The decision for an import upload goes through `policy.can_import_with_token(user, token)`: a live token owned by the account, holding `imports`, whose owner's role may import (no token: the role alone). The auth class asks the same module for the scope (item 43i).
