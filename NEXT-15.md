# NEXT-15 (item 15, T9 backend: home-period detection and endpoints; lane 1)

Fold into NEXT.md at merge, then delete.

- **Done:** detection (`travel/history/home_detection.py`), suggestion writer, validation and
  coverage hook (`home_periods.py`), endpoints (`home_api.py`, mounted in the history router),
  nightly job `home_periods` (03:47 UTC), queued run after each Timeline/GPX import
  (`history.detect_homes`, queueing lock per user), coverage refresh task
  `history.refresh_coverage_range`. Migration history 0016 (Viewers write no home periods).
  D-160; home-history.md §10.3; api.md; permissions.md §6.3 (row + RLS table); phases.md 2.5.
- **At merge:** the later of 15/30 to merge regenerates `frontend/src/api/openapi.json` and the
  client. Apply history 0016 in dev. Optionally run `./dev manage shell -c "from
  travel.core.jobs import run_job; print(run_job('home_periods'))"` in dev to get suggestions for
  the real history before item 16 (suggestions only; nothing confirmed is touched).
- **Tests (lane):** `./dev test-quick` backend 3073 passed; frontend type-check + 42 Vitest files
  green after the schema fix below; `./dev lint` green.
- **Schema names:** the endpoints use literals for kind/status, because Ninja names an enum schema
  after its class and `Kind`/`Status` already exist (using `HomePeriod.Kind` retyped the upload
  kind in the generated client). Existing schemas and paths are unchanged; only additions.
- **Scale:** `./dev manage shell -c "from tests.scale.home_scale import main; main()"` (lane or
  dev; makes and deletes its own throwaway user). Numbers in D-160 (10).

## For item 16 (frontend only)

- Endpoints (operation ids): `listHomePeriods` (`person`, `status` repeatable, default
  suggested+confirmed; `kind`; `include_shared`), `listHomeSuggestions`, `validateHomePeriods`
  (`person`, default own: `gaps` [{after_id, before_id, start, end, days}], `overlaps`,
  `current_ids`), `createHomePeriod`, `updateHomePeriod` (PATCH: send only changed fields;
  `status: "confirmed" | "rejected"`), `deleteHomePeriod`, `detectHomePeriods` (202 `{queued}`).
- Rows: `lon`/`lat` (null when only an address), `address`, `label`, `near` (gazetteer label to
  show for a pin), `valid_from`/`valid_to` (null `valid_to` = current home; null `valid_from` =
  since always), precisions (`day`, `month`, `year`, `approximate`, `exact`), `kind` (home,
  long_stay), `status`, `source` (manual, detected), `evidence` (detection: `first_night`,
  `last_night`, `nights_here`, `known_nights`, `share`, `google_home_hint`, optional `move_gap`
  {last_night_before, first_night_here}, `open_ended`, `starts_with_data`), `editable`.
- Any edit of a suggestion confirms it. Reject only detected rows (manual: delete). A rejected row
  can only be confirmed (status) or deleted. 409 on create/edit/confirm = overlap with a confirmed
  period of the same person and kind: body `{detail, conflicts: [{id, valid_from, valid_to}]}`;
  offer "allow overlap" (both periods need `overlap_allowed`). 422: no pin and no address,
  `valid_to` before `valid_from`, lon without lat.
- Moving a pin: send `lon` and `lat` together (both null clears the pin; needs an address).
- Address search (§10.2 "geocoded against GeoNames"): use the existing city search
  (`/geo` gazetteer endpoints) to centre the map, then the user drops the pin; no address
  geocoder exists.
- Only own people: `person_id` on create must be the caller's person or one they created without
  an account; others give 403.

## Open notes

- Real-data tuning: thresholds are §10.1's; check suggestions against Adam's real history once
  merged (dev DB) and adjust in a follow-up if needed (D-160 (1)).
- Item 18 (trip detection) can reuse `home_detection.locate_nights` for night locations and the
  confirmed home/long-stay periods as the home reference (trip-detection.md step 1).
