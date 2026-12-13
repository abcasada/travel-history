# Photos and Immich

Moved from PLAN.md §16 on 2026-11-10. Section numbers (§N.M) are kept so references
like "PLAN.md §N" still resolve; the section map in PLAN.md says which file holds each §.

## 16. Photos and Immich

### 16.1 Basic photos (phase 7)

- One cover image per trip plus up to `photo_limit_per_contributor` photos (default 10,
  configurable per trip) per contributor. The owner and participants (as contributions) add them.
- On upload, the worker decodes the image (Pillow, with pillow-heif for HEIC), applies the EXIF
  orientation, reads the capture time (EXIF `DateTimeOriginal` + `OffsetTimeOriginal`, else trip
  time zone), and writes two **new** files with no metadata at all: a display copy (longest edge
  2048 px, WebP/JPEG q≈82) and a thumbnail (400 px). Originals are discarded after processing.
- Files live on the HDD: `/bulk/media/<trip>/<media id>-display.webp`, `-thumb.webp`.
  Served through Django with permission checks (`Cache-Control: private`), never from a public
  static path. Public pages serve the same stripped copies via the public renderer.
- No map placement or location features for basic photos (they have no location).
- Tests: a synthetic JPEG with GPS, camera serial and comment tags in EXIF/XMP/IPTC comes out
  with none of them; the capture time is preserved in the DB.

**As built (item 31, 2026-12-06, D-220):**

- **Upload:** the import uploads' chunk protocol on a photo session (`media.PhotoUpload`, the
  uploader's own rows under RLS): `POST /trips/{id}/photos/uploads {size}` (owner and
  participants, Members and the Admin; 403 for Viewers and others who see the trip), then
  `PUT /photos/uploads/{id}/chunks/{n}` (header `X-Chunk-SHA256`), `POST …/complete`, and
  `GET /photos/uploads/{id}` until `status` is `done` (with `media_id`) or `failed` (with a
  sentence in `error`). Limits: 40 MiB per file (`TRAVEL_PHOTO_MAX_BYTES`), the trip's
  `photo_limit_per_contributor` counting uploads still on their way (409), 64 MP decoded
  (`TRAVEL_PHOTO_MAX_PIXELS`; checked from the header first; large JPEGs decode at a reduced
  scale). JPEG, HEIC/HEIF, PNG and WebP are recognised by content; anything else fails.
- **Processing** (`travel/media/processing.py`, worker job `media.process_photo`, one photo at a
  time): capture time and orientation read first; decode; shrink to 2048 px; ICC profile applied
  to sRGB, never kept; orientation applied; a new image built from the bare pixels; WebP q82
  display (2048 px) and thumbnail (400 px), each checked to contain nothing but its VP8/VP8L
  image chunk; the original deleted. Capture time: with the camera's OffsetTimeOriginal, UTC +
  `captured_tz` "+HH:MM"; else the trip's zone at that moment (its latest timed leg end or stop,
  `travel/media/zones.py`), an IANA name; else the wall-clock time as UTC with no zone.
- **Files:** `/bulk/media/<trip>/<upload id>-display.webp` and `-thumb.webp` (a random name: files
  are written before the row exists, so no row points at a missing file). Deleting a photo
  deletes its files and deleting a trip its folder, once the transaction commits. The nightly
  `photo_sweep` job (per trip owner) deletes unreferenced files over an hour old, reports rows
  with missing files (never deletes them), and fails stalled uploads. It skips a trip that a
  merge or join holds (its `trips_merge:<id>` lock): the merge links photos into the survivor's
  folder, with their old mtime, before it commits their rows (delta review M-2, D-400).
- **Serving:** `GET /media/{id}/thumb` and `/display` through Django, to anyone who can see the
  trip, `Cache-Control: private, max-age=3600`, `nosniff`, the app's CSP and frame denial. No
  static path; nothing public until T37 (the public renderer will copy chosen photos into its
  own snapshot tables then).
- **Cover:** `PUT /trips/{id}/cover {media_id | null}`, the trip's core editors only, any photo
  of that trip (a participant's photo becomes the cover only when the owner picks it). The trip
  list shows the cover's thumbnail.
- **UI:** a Photos section on the trip page (desktop and mobile): thumbnails, a viewer (Make
  cover, Delete as allowed), "+ Photos" with the remaining allowance; uploads hold the unsaved-
  input guard (D-131); offline, adding is refused with a sentence.
- **Tests:** `tests/test_photos.py` (synthetic JPEG, HEIC, PNG and WebP carrying EXIF GPS,
  serials, maker note, comments, XMP, IPTC, ICC: none survive; capture time, orientation, sizes,
  limits, non-images, the sweep, file cleanup, serving headers),
  `tests/permissions/test_photos_api.py` (SQL/RLS, policy and API per actor), Vitest
  (`PhotosSection.test.tsx`, `chunkedUpload.test.ts`), and the e2e smoke test (uploads a
  synthetic picture in both shells and waits for its thumbnail).

### 16.2 Immich (phase 10 — designed now, not built)

- **Per-user connection:** each user stores their own Immich base URL + API key
  (`integration_setting`, key encrypted with Fernet; never returned to the client; base URL
  validated against SSRF rules — LAN Immich is allowed explicitly by config, since Immich will run
  on this server).
- **Links, not copies:** `media.source = immich`, `media.external_id = <asset id>`; trips, legs and
  stops link to Immich asset ids. Originals never enter this app.
- **Suggestions:** for a trip, query the owner's Immich for assets taken inside the trip window
  (metadata search with taken-after/taken-before); the user confirms which to link.
- **Viewing:** the backend proxies thumbnails/previews using the **photo owner's** credentials and
  enforces the trip's visibility, so viewers need no Immich account. Responses are
  `Cache-Control: private`.
- **Public pages:** for public trips the snapshot builder fetches the chosen previews once,
  re-encodes them without metadata (location stripped) and stores the stripped derivative like a
  basic photo; public pages never proxy live to Immich.
- **Swap:** any trip image, including the cover, can be swapped between a basic photo and an
  Immich asset (same `media` row, different `source`).
- **Optional later:** write GPS from location history back to Immich assets lacking it (asset
  update with latitude/longitude), only for the user's own assets, with preview and confirmation.
