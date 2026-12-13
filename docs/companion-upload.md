# Companion app: photo uploads

How the Android companion app (phase 9, [android-desktop.md](design/android-desktop.md) §19.1)
or any other client sends photos to a trip. Built in work-order item 32b (D-290). The photo
pipeline itself is item 31's (D-220, [photos.md](design/photos.md) §16.1): the server re-encodes
each photo into a clean WebP and keeps nothing of the original.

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
  title and dates only.

Nothing else. Every other endpoint answers 401 to it, including the photo files themselves, the
web app's trip list and the uploads another device or the browser started. It can't read
anything else about trips, nor photos or history: a trip it can't add photos to answers 404,
the same as a trip that doesn't exist. The database enforces the same (row-level security gives
the token's requests their own narrow context, in which trip rows are closed: the upload check
learns only the trip's photo limit through one database function, D-410; and the picker's list
is a view that shows only those four columns, only to a token with `trips_read`).

A token made before the trip list existed has `photos` only and gets `403` from the list. The
Upload devices page says so; add the device again for a token with both scopes (a scope is
never added to a token in place: what a paired phone may read is widened only by pairing it
again).

The server stores only the token's SHA-256 and the first 8 characters for the device list. It
never logs the token. **Revoke** a device on the same page: the token stops working at once
(401), its uploads still receiving chunks are aborted and those waiting for the worker fail.
Revoking is final; add the device again for a new token.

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
{"token_prefix": "upl_AbCd", "name": "Phone", "scopes": ["photos", "trips_read"],
 "photo_limits": {"max_bytes": 41943040, "chunk_bytes": 33554432, "max_pixels": 64000000,
                  "formats": ["jpeg", "png", "webp", "heif"]}}
```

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

Formats: JPEG, PNG, WebP, HEIC/HEIF. Only the capture time survives the re-encode; location and
every other metadata are dropped.

## Errors

Every error is JSON `{"detail": "<sentence>"}`.

| Status | Meaning |
|---|---|
| `401` | No token, a malformed, unknown or revoked one, an account that is deactivated or now a Viewer, or an endpoint the token can't use |
| `403` | The trip list for a token without `trips_read` (paired before it existed: pair again) |
| `404` | A trip the token can't add photos to (or that doesn't exist); an upload that isn't this token's |
| `409` | Wrong chunk index; complete before every byte; the trip's photo limit |
| `410` | The partial file is gone: start over |
| `411` | An unreadable `Content-Length` on a chunk (send one with every chunk; without it the chunk counts as empty and gets `413`) |
| `413` | Photo or chunk too large; more data than the declared size |
| `422` | Missing `X-Chunk-SHA256`; checksum mismatch; a short chunk that isn't the last; an empty file |
| `429` | Rate limit: wait `Retry-After` seconds |

The upload's `failed` errors come from the worker: not an image or an unsupported format, too
many pixels, the trip's limit reached, "you can no longer add photos to this trip" (the account
was removed from the trip meanwhile), "the upload device was revoked".

## Not yet

- **Timeline and GPX uploads** with the token: not in its scope yet (D-290 (4)); the import
  upload API (`/api/v1/uploads`) needs a browser session or the companion's OIDC sign-in.
- The trip list is built (item 44b, D-390, above); the Android app still takes a typed number
  as the fallback ([android.md](android.md)).
