# NEXT-31 (item 31, T31 basic photos; lane 1, branch item/31)

Status: done (D-220; fold into NEXT.md at merge).

- Built: `media.PhotoUpload` (media 0004, owner-only RLS), chunked photo uploads
  (`POST /trips/{id}/photos/uploads`, `/photos/uploads/{id}[/chunks/{n}|/complete]`), worker job
  `media.process_photo` (queue imports, lock `photo-processing`), clean WebP renditions (2048 /
  400 px), serving `/media/{id}/thumb|display` (private cache), `PUT /trips/{id}/cover`, file
  deletion on photo/trip delete (post_delete signals, after commit), job `photo_sweep`
  (03:29 UTC), Photos section on the trip page (both shells), cover thumbnail in the trip list.
- Shared files touched (small): `travel/core/jobs.py` (one registration), `travel/core/bodylimit.py`
  (chunk path regex also matches `/photos/uploads/…/chunks/…`), `travel/history/uploads.py`
  (`receive_chunk` takes an optional part `path`), `travel/trips/api.py` (two docstrings),
  `tests/permissions/test_matrix.py` (cover row asks the policy), `config/api.py`, settings
  (`TRAVEL_PHOTO_MAX_BYTES` 40 MiB, `TRAVEL_PHOTO_MAX_PIXELS` 64 MP). No `core.policy` change.
- At the merge after item 18: regenerate openapi.json and the client; media 0004 depends on
  trips 0009 only.
- e2e: the first run failed at the known raw-history map wait (43f), the rerun was green.

## For item 32b (bearer-token photo upload)

- The photo endpoints already sit on the API's default auth (`BrowserSession`, `OidcBearer`), so
  a bearer request reaches them; 32b adds item 7's hashed, revocable device-token pattern (or the
  companion's OIDC mapping, see NEXT.md's 40c-1 note) and decides whether photo uploads record
  their origin (`PhotoUpload` has no `uploaded_via`; add a field in a new migration if wanted).
- Flow for docs: `POST /trips/{id}/photos/uploads {size}` → `PUT …/chunks/{n}` (raw bytes,
  `X-Chunk-SHA256`, ≤ `chunk_size`; a retried last chunk is harmless; 409 → `GET` the session
  and resume at `next_index`; 410 → the part file is gone, start over) → `POST …/complete` (202)
  → poll `GET /photos/uploads/{id}` until `done` (`media_id`) or `failed` (`error`).
- Limits to document: 40 MiB, 64 MP, per-contributor limit counting uploads in progress (409),
  JPEG/HEIC/PNG/WebP by content; stalled uploads fail after a day.
