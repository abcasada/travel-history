# NEXT-31 (item 31, T31 basic photos; lane 1, branch item/31)

Status: in progress. Backend, permission tests, frontend and Vitest done and committed; e2e and
docs next.

- Built: `media.PhotoUpload` (media 0004, owner-only RLS), chunked photo uploads
  (`/trips/{id}/photos/uploads`, `/photos/uploads/{id}[/chunks/{n}|/complete]`), worker job
  `media.process_photo` (lock `photo-processing`), clean WebP renditions, serving
  `/media/{id}/thumb|display`, `PUT /trips/{id}/cover`, file deletion on photo/trip delete
  (signals), job `photo_sweep` (03:29 UTC), PhotosSection on the trip page, cover in the list.
- Decision: D-220 (to write in docs/decisions.md).
