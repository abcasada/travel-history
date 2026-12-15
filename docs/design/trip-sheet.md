# Trip spreadsheet import

New section (2026-11-18). Decision D-95 (approved 2026-11-18); Q-18 to Q-21 answered (PLAN.md
§25). Backend built in work-order item 14c-1 (2026-11-24, `backend/travel/trips/sheet/`, D-100 to
D-102, §28.12); the preview UI in item 14c-2 (2026-11-24, `frontend/src/imports/`, §28.13). Template: [docs/trips/trip-template.xlsx](../trips/trip-template.xlsx),
rebuilt by `scripts/make_trip_template.py` (SYNTHETIC example), which also writes the copy the app
serves (`backend/travel/trips/sheet/trip-template.xlsx`).

## 28. Trip spreadsheet import

Adam's request (2026-11-18): enter trips in a spreadsheet as stops and legs, with legs referring
to stops by row number in the same tab; a template with a second row of column headers for the
legs, which the importer looks for, so the number of stop rows above it can vary.

The importer is a client of the trips service layer: everything it writes goes through the same
functions, policy checks and RLS as the API ([api.md](api.md) §17, [permissions.md](permissions.md)
§6.3). It reuses the flight import's normalisers and date-aware code resolvers
([flights.md](flights.md) §12.2–12.3) and the GeoNames gazetteer of work-order item 14
(`GET /reference/places`).

### 28.1 File and tabs

- **`.xlsx` only.** Excel, LibreOffice, Numbers and Google Sheets all save it; `.xls` and `.ods`
  are saved as `.xlsx` first. CSV can't hold several tabs.
- **One trip per tab.** Leg row numbers are local to a tab, so a tab is the natural unit: a trip
  can be copied from the example, viewed whole, and re-imported on its own. The parser reads a tab
  as a sequence of sections (trip block, stops, legs), so allowing several trips per tab later,
  each starting with its own trip block, extends the format without changing it (Q-21).
- **Skipped tabs:** `Instructions` and any tab whose name starts with `_` (the template's
  `_Example`, so a forgotten example never becomes a trip). Hidden tabs are imported: hiding is a
  view setting.
- **Limits:** file ≤ 10 MB; uncompressed zip members ≤ 100 MB in all (checked before parsing);
  ≤ 500 trip tabs; ≤ 2,000 rows and 40 columns read per tab. Read with openpyxl in read-only
  mode; `defusedxml` is added to the requirements so openpyxl parses the XML safely (it uses it
  when installed). Formulas are never evaluated (§28.5 reads two forms from the formula text).

### 28.2 Tab layout

```
row  A           B                         C       D      E                 …
1    Title       Example: Colorado and …                                       ┐ trip block
2    Key         example-southwest-2015                                        │ (optional)
…    Start, End, Purpose, People, Tags, Visibility, Notes                      ┘
11   Stop        Place                     Name    Kind   Arrive    …          ← stops header
12   home        Kansas City, MO, US               waypoint …                    ┐ any number
13               DEN                               waypoint …                    │ of stop rows,
…                                                                              ┘ blank rows ok
22   Leg         From        To            Mode    Depart Arrive   …           ← legs header
23   out         12          13            flight  …                             ┐ to the end
24               13          springs       drive   …                             ┘ of the tab
```

- **Finding the blocks.** Scanning from row 1, the *stops header* is the first row with a cell
  `Place`; the *legs header* is the first later row with cells `From`, `To` and `Mode`. Header
  matching ignores case, surrounding spaces and a trailing `:` or `*`; column order is free.
- **Trip block:** the rows above the stops header, a field label in column A and its value in
  column B. It is optional: with no trip block, row 1 can be the stops header, the title and
  key default to the tab name and the dates come from the stops and legs (Q-18).
- **Stops block:** the rows between the two headers. **Legs block:** the rows after the legs
  header. A row with nothing in a known column is blank and skipped. Either block may be absent
  (a flights-only trip needs no stops, §28.5).
- **Unknown columns** (Adam's own, such as Cost) are ignored, with one info line per tab. A
  non-empty row in the trip block whose label isn't a field is a warning and ignored.

### 28.3 Trip fields

| Field | Format | Blank means | Stored as |
|---|---|---|---|
| Title | text ≤ 200 | the tab name | `trip.title` |
| Key | text ≤ 100 | the tab name | `trip_sheet_link.key` (§28.9): trimmed, case-folded, spaces collapsed; unique within the workbook and per owner |
| Start, End | `YYYY-MM-DD` or a date cell; `YYYY-MM` or `YYYY` (precision month/year: first and last day); `~`, `c.`, `ca.`, `circa`, `about`, `around`, `approx.` in front or `?` after (`~1987`, `about 1987-06`, `1987?`) makes the trip's precision `approximate` (item 47) | earliest / latest local date of the stops and legs; a problem if nothing gives a date | `start_date`, `end_date`, `date_precision` |
| Purpose | one of the caller's purposes (case-insensitive, archived included) | none | `trip.purpose`; unknown → problem listing the known names |
| People | names separated by `;`; `me` = the caller's own person | nobody | `trip_participant`. Matched by `display_name` or `nickname` (case-insensitive; item 47) among the persons the caller can see; unknown or several matches (two people of that name, or one's name another's nickname) → problem (Q-20), never a guess; `me` without a linked person → problem ("Add me" first) |
| Tags | names separated by `;` | none | the caller's tags; unknown names are created (the preview lists them) |
| Visibility | `private`, `participants`, `family` | the purpose's default (D-90) | `trip.visibility`; `public` is refused until phase 8 |
| Notes | text | none | `trip.notes` |
| Review (or Needs review) | text ≤ 500 (`no`, `n`, `false`, `0`, `-` count as blank) | nothing | an open review flag (`reason = other`, `details = {source: trip_sheet_marker, note}`) and `needs_review`, so the trip is listed on /review until marked reviewed; once per note (item 47) |

Imported trips are `status = confirmed`, `source = sheet_import` (new choice), owned by the
caller, with `edited_in_app_at` left empty.

### 28.4 Stops

| Column | Format | Notes |
|---|---|---|
| Stop | optional label ≤ 40, containing a letter | Lets legs say `springs` instead of a row number; unique per tab (case-insensitive). The letter rule keeps a label from reading as a row number. |
| Place | see below | required on a non-blank stop row |
| Name | text | the place's display name; default the gazetteer or airport name, or the coordinates |
| Kind | `lodging`, `destination`, `visit`, `waypoint`; everyday words map to them (item 47): campground, campsite, camping, camp, RV park, hotel, motel, inn, cabin, lodge, B&B, hostel, stay, overnight → lodging; sight, attraction, relatives, family, friends → visit; stopover, stop, pass(ing) through → waypoint | default `destination`; the word itself isn't kept (write "KOA campground" as the Name) |
| Arrive, Depart | local time (§28.6) | optional |
| Time zone | IANA name | default from the place (§28.6) |
| Notes | text ≤ 20,000 | `stop.notes` (item 14b): private, never in a public snapshot (§6.5) |

**Place**, read in this order:

1. `geonames:<id>`: that gazetteer place.
2. **Coordinates** `lat, lon` in decimal degrees (also separated by a space or `;`), latitude
   first as in the app's place input. Out of range → problem.
3. **Airport code:** exactly 3 (IATA) or 4 (ICAO) capital letters, or `airport:<code>` in any
   case. Resolved with `resolve_airport(code, date)` (D-88) at the stop's arrival date (else
   departure, else trip start), with the flight import's reasons (`ambiguous_airport`,
   `airport_closed`, …).
4. Otherwise a **city**: `Name[, region][, country]`, the region as admin-1 code or name, the
   country as ISO code or name. Matched exactly on the gazetteer's names and alternate names
   (accents and case folded), filtered by the qualifiers. **One match → resolved. Several →
   problem `ambiguous_place`** listing up to five candidates, each with the exact text that
   would pick it (`Paris, Île-de-France, FR` or `geonames:<id>`). None → `unknown_place` with the
   nearest names. Population ranks the picker's suggestions (item 14) but never chooses for the
   importer.

The stop's `place` is the caller's own `Place` with the same GeoNames id, the same airport, or
the same coordinates and name; otherwise a new one (`source = manual`, with `geonames_id`,
`country_code`, `admin1_code` when known). Stops are not tied to a leg (`stop.leg` stays empty).

### 28.5 Legs

| Column | Leg field | Notes |
|---|---|---|
| Leg | (identity only) | optional label, used to recognise the leg on re-import (§28.9) |
| From, To | `origin_stop`, `destination_stop` | a stop reference (below). May be blank on a flight whose airport column is filled: a connection airport needn't be a stop. |
| Mode | `mode` | `drive`, `flight`, `train`, `bus`, `boat`, `walk`, `other`; also car/auto, plane/air/fly, rail, coach, ferry/ship, foot/hike |
| Depart, Arrive | `start_utc`, `end_utc`, `time_precision` | local times (§28.6) |
| Depart zone, Arrive zone | `start_tz`, `end_tz` | default: the origin / destination stop's zone, else the airport's |
| From airport, To airport | `origin_airport`, `destination_airport` | code, resolved by the departure date. Blank and the stop is an airport → that airport. A flight with neither → problem `missing_airport`. On other modes: warning, ignored. |
| Airline, Flight, Aircraft, Registration, Seat, Cabin | the flight fields | the flight template's formats and resolvers; `WN 1234` gives the airline when Airline is blank; an unknown aircraft is a warning. On other modes: warning, ignored. |
| Vehicle | `vehicle` | nickname of a vehicle the caller may use (`can_use_vehicle`); unknown or several → problem |
| People | participant overrides | only when the leg's people differ from the trip's: exactly these people, stored as include/exclude overrides relative to the trip's set |
| Notes | `notes` | text ≤ 20,000 (item 14b): private, never in a public snapshot (§6.5) |

`sequence` is the row order; `author` the caller; `participant_scope = trip`; `origin_label` /
`destination_label` the stop names or airport codes; `import_batch` the batch.

**Stop references.** A From or To cell holds one of:

- a **row number** as shown on the sheet's left edge (`14`; a number cell `14.0` too);
- a stop **label** (`springs`);
- a **formula** `=ROW(B14)`, `=B14` or `=$A$14`: the referenced row is read from the formula
  text. Spreadsheets rewrite such references when rows are inserted, so they follow the stop.

The reference must land on a non-blank row of the same tab's stops block; otherwise a problem
names the row and the block's range ("row 31 is not a stop; stops are rows 12–19").

**Inserting rows.** Typed numbers don't follow inserted rows; that's the format's one trap. Three
defences: labels (recommended for anything that may be re-imported), the `=ROW()` formula, and a
preview that shows every leg as *stop name → stop name* with these warnings: a leg that doesn't
start where the previous one ended; a leg that departs before its origin stop's arrival or
arrives after its destination stop's departure (only for a stop the tab visits once (D-340): a stop the legs
reach or leave twice, such as the first stop of a round trip, has one Arrive and one Depart that can't
bind both visits, so those two checks skip it; legs out of order still show); legs out of time order; a flight between stops
less than 50 km apart.

**Routes.** The import never creates, changes or recomputes a route on an existing leg (rule 5).
A new flight leg gets its great-circle version from the flight grouping's function (§12.4, item
11) once that exists; drive legs are routed later in the app.

### 28.6 Times and zones

- **Cells:** a date-time cell (read as wall-clock time in the row's zone), a date cell, or text
  `YYYY-MM-DD HH:MM[:SS]`, `YYYY-MM-DD`, `YYYY-MM`, `YYYY`, `14 Mar 2015`, and times like
  `7:05 PM` (the flight normaliser). Slash dates are read month first only when unambiguous
  (`3/14/2015`); `3/4/2015` is a problem (`ambiguous_date`). An offset (`2015-11-01 01:30 -05:00`)
  may be appended to settle a repeated hour.
- **Storage:** UTC plus the IANA zone (CLAUDE.md). A date-only value is stored as local midnight
  with precision `day` (month and year likewise). Legs have `time_precision`; stops get a new
  `time_precision` column (same enum, default `exact`) so a date-only stop isn't shown as
  midnight.
- **Zone when blank:** a city stop takes its gazetteer place's own zone (cities500's `timezone`
  column, which item 14's loader must keep); an airport or coordinates take the zone of the
  nearest gazetteer place within 50 km in the same country, shown as info in the preview; nothing
  near → problem `unknown_zone` ("type a Time zone"). A leg's zones default to its stops' or
  airports' zones. Zone boundaries (Arizona and the Navajo Nation, Indiana) can make the nearest
  place wrong; a time-zone boundary dataset could replace the rule later.
- **Never guessed:** a local time that doesn't exist (spring-forward gap) is a problem; one that
  happens twice (fall-back) without an offset is a problem listing both offsets.
- End before start (trip dates, stop arrive/depart, leg depart/arrive in UTC) is a problem.

### 28.7 Validation and the error report

- Each issue: tab, row, column (letter and header), field, severity (`problem`, `warning`,
  `info`), reason code, message, and a fix hint or candidates.
- **Problems block their tab only:** a tab with a problem can't be imported; clean tabs can.
  Workbook-level problems (two tabs with the same key, file too large) block the tabs involved.
- **Reasons:** the flight import's (`missing_field`, `bad_date`, `unknown_airport`,
  `ambiguous_airport`, `airport_closed`, `unknown_airline`, `ambiguous_airline`) plus
  `bad_time`, `ambiguous_date`, `ambiguous_time`, `nonexistent_time`, `unknown_zone`,
  `unknown_place`, `ambiguous_place`, `missing_airport`, `bad_reference` (not a stop row,
  unknown label), `duplicate_label`, `duplicate_key`, `unknown_person`, `ambiguous_person`,
  `unknown_purpose`, `unknown_vehicle`, `ambiguous_vehicle`, `bad_value` (kind, mode, cabin,
  visibility), `end_before_start`, `no_dates`, `too_large`.
- The preview lists issues by tab, sorted by row; a "Download report" button saves them as CSV
  (`tab,row,column,severity,reason,message,hint`) through the files adapter. The CLI writes the
  same CSV next to the input in `data/private/`.

### 28.8 Upload, preview, commit

1. **Upload** through the chunked upload API with kind `trip_sheet` (new `import_batch.kind`). The
   file is archived as the caller's `raw_file` (immutable, 0440, own-only; rules 12 and 1).
   Identical bytes → the existing batch is shown again.
2. **Parse** in the worker: one `trip_sheet_record` per trip tab (raw history, own-only RLS,
   append-only): batch, tab name and position, key, the normalised content (trip fields, stops,
   legs with resolved ids and UTC times), `content_hash`, issues. The batch moves to a new status
   `preview`. Parsing never writes trips.
3. **Preview** (`GET /imports/{id}/trip-sheet`): per tab, its outcome (*new*, *update*,
   *identical*, *review* because edited in the app, *skipped* because deleted in the app,
   *blocked* by problems), its issues, and the diff against the trip: trip fields old → new,
   stops and legs added, changed (field by field) and kept-not-in-sheet. A map layer draws the
   open tab's stops and legs (straight lines, great-circle for flights).
4. **Commit** (`POST /imports/{id}/commit`, `{records: [ids]}`, default every importable tab):
   one transaction per tab, as the caller under RLS, through `travel.trips.services`. A target
   trip changed since the preview (its `updated_at` is newer than the preview's snapshot) →
   409, preview again. The record and the link store the outcome; the batch becomes `done` with
   a summary. **Discard** (`POST /imports/{id}/discard`) ends the batch; the raw file stays.
5. **CLI:** `./dev manage trips_sheet_import <email> <file.xlsx>` prints the preview and writes
   the report; `--commit` applies every importable tab. Like `flights_import`, it runs as
   `travel_app` in the user's context, never as the owner role.

**UI** (frontend-patterns.md): an `imports/` feature folder. An imports page (upload, the
template link, the caller's batches) and a preview page `/imports/:id` with one card per tab
(outcome badge, issue table with row and column, diff) and an "Import N trips" button. Both
shells show the preview; its map layer is registered in `MapLayers` and draws only on that page.
Controls follow API flags (`can_commit`), never role checks. The template is served at
`GET /trips/sheet-template.xlsx` (the committed file).

### 28.9 Re-import

**Identity.**

- **Trip:** `trip_sheet_link` (owner, key unique per owner, `trip` → trip, set null on delete,
  last applied record, `applied_hash`, `applied_at`; own-only RLS). A link table rather than a
  column on `trip`, so a trip deleted in the app is remembered (rule 7). Keys match only the
  caller's own trips.
- **Stop:** its label, else place identity + local arrival (or departure) date + occurrence.
  **Leg:** its label, else mode + origin and destination (stop key or airport) + local departure
  date + occurrence. Stored as `sheet_key` on `stop` and `leg` (new columns, empty for rows made
  in the app); stops also get `import_batch`. Changing an unlabelled stop's place or date changes
  its key, so it shows as one new stop plus one kept-not-in-sheet; the preview puts them side by
  side and suggests a label.

**Outcome per tab.**

| Situation | Result |
|---|---|
| No link for the key | New trip and link. |
| Link; content hash equals `applied_hash` | Identical: nothing written. |
| Link; trip not edited in the app since `applied_at` | Update: matched stops and legs updated field by field, new ones inserted, ones missing from the sheet **kept** and listed. Sheet legs take the sheet's order; kept legs keep their place by time. A blank cell means "not given" and never clears a value. People and tags are only added. |
| Link; trip edited in the app since `applied_at` (`edited_in_app_at`, or a saved route version on one of its legs) | Nothing changes (rule 7): a `review_flag(source_changed)` holds the batch, record and diff; one open flag per trip and content hash. Resolving it later may apply the sheet version explicitly (§28.14). |
| Link; trip deleted in the app | Skipped; the preview says when. Re-creating it is an explicit per-tab choice in the preview, off by default. |
| Link; the trip now belongs to someone else (transfer) | Skipped with an info line. |

**Absence is never deletion (rule 6).** A tab missing from a later workbook leaves its trip
alone; a missing row leaves its stop or leg alone. The preview lists what the sheet no longer
has. Recommended (Q-19): the preview offers a per-trip, unticked "Also remove these N stops and
legs from the trip", listing them. That is a deletion the user asks for, row by row, not one
inferred from absence. Without it, cleanup happens in the app, which marks the trip edited and
sends later sheet changes to the review queue.

Never touched by a re-import: contributed legs, notes, photos, tracks and other people's tags;
participants and tags already on the trip; route versions.

**Flights in both lists.** Item 11 (flight grouping, T14) must link an imported `flight_record`
to an existing flight leg of the same owner with the same date, airports and flight number
instead of creating a second leg; the sheet preview shows the match as info.

### 28.10 Ownership and permissions

- **Who:** `policy.can_import` (Admin and Member). Viewers get 403; the upload kind is refused
  like other imports.
- **What it creates** is owned or authored by the caller. A key never matches another user's
  trip, so the importer never edits someone else's trip, even where the Admin could in the app.
- **Lookups** run under the caller's RLS: persons the caller can see, own purposes, tags and
  places, vehicles the caller may use.
- **Writes** go through `travel.trips.services` with the API's checks (`can_create`,
  `can_add_participant`, `can_use_place`, `can_tag_trip`, `can_use_vehicle`,
  `can_set_leg_participation`), backed by RLS as `travel_app` with the transaction-local
  `app.user_id`.
- **New tables** `trip_sheet_record` and `trip_sheet_link` are own-only (the raw-history row of
  §6.3). New matrix rows: `import_trip_sheet`, `commit_own_trip_sheet`,
  `commit_other_users_batch` (never), `reimport_other_users_trip` (never), tested at the API
  and as `travel_app` (rule 3).
- **Never public** through an import.

### 28.11 Data model changes (for the importer item)

`import_batch.kind` + `trip_sheet`; `import_batch.status` + `preview`, `discarded`;
`trip.source` + `sheet_import`; `stop.time_precision`, `stop.sheet_key`, `stop.import_batch`;
`leg.sheet_key`; tables `trip_sheet_record`, `trip_sheet_link` (RLS in the same migration).
data-model.md §5.3 and §5.5 get the rows when the item lands.

### 28.12 As built (item 14c-1)

- **Code:** `travel/trips/sheet/` — `reader` (limits, defusedxml check, read-only openpyxl),
  `layout` (blocks), `values` (cells, times, zones, references), `resolve` (places, zones, the
  caller's people, purposes, tags, vehicles), `parse`, `plan` (outcome + diff), `commit`,
  `importer` (worker step, CSV report), `api`. CLI `trips_sheet_import` (`--commit`,
  `--create-people`, `--recreate`).
- **Outcomes in the API:** `new`, `update`, `identical`, `review`, `deleted` and `transferred`
  (both skipped), `blocked`. A record's stored outcome after the commit is `created`,
  `updated`, `identical`, `review` or `skipped`.
- **Commit body** (D-101): `records` (default every importable tab), `seen` (each tab's
  `trip_updated_at` from the preview; a mismatch is 409 with the stale record ids, nothing
  written), and the per-tab choices as record-id lists: `create_people` (Q-20), `recreate`
  (a trip deleted in the app), `remove_missing` (Q-19).
- **Identical bytes** (D-100): shown again as `duplicate` while a preview of them is open;
  otherwise parsed again, since the outcome depends on the trips as they are now.
- **Writes** (D-102): through `travel.trips.services` with `in_app=False` (no
  `edited_in_app_at`; only `updated_at` moves), so rule 7's "edited in the app" means a person
  edited it. A stop's Name is its place's name: a place is reused only with the same GeoNames
  id (or coordinates) *and* name, so a renamed stop gets another place and a shared place is
  never renamed. On update, dates the sheet doesn't give only widen the trip; people, tags and
  a leg's people are only added; times are written with the zone they were computed in.
- **Content hash** leaves out row numbers and which tags or people are new at parse time, so
  inserting rows or adding a person in the app doesn't make an unchanged tab look changed.
- **Not yet:** unknown-airline and aircraft resolution use the flight reference data as is;
  GeoNames alternate names aren't loaded (exact matching uses `name` and `asciiname`); a
  review flag's "apply the sheet version" action came with item 43g (§28.14); new
  flight legs get no great-circle route until item 11.

### 28.13 As built (item 14c-2, the preview UI)

- **Where:** `frontend/src/imports/`. `/imports` (the trip list's Import link and the account
  menu's "Import trips from a spreadsheet"): upload (`.xlsx` only, chunked upload kind
  `trip_sheet`), the template link, the caller's sheet imports. An upload opens `/imports/:id`,
  which polls `GET /imports/{id}` while the worker reads the file, then shows the preview; a
  `duplicate` links to the open preview of the same bytes (D-100). Both shells render it.
- **Per tab:** outcome badge, "Import this tab" (ticked for importable tabs; unticking leaves
  it out of `records`), the issue table (row, column letter and header, severity, message, hint,
  candidates as the exact text to type), and the diff (trip fields old → new, people and tags
  added, stops and legs added / changed field by field / not in the sheet and kept).
- **Unticked options** (all off until ticked, sent as record-id lists, D-101): "Create these
  people" wherever a tab has `unknown_people` (Q-20; a tab blocked only by creatable people
  becomes importable when ticked, mirroring the server's `plan.problems`); "Re-create this trip"
  on `deleted`; "Also remove the N stops and legs the sheet no longer has" on `update` tabs with
  kept rows (Q-19).
- **Commit:** one sticky bar ("Import N trips", "Discard"). The body carries `records` and
  `seen` for the chosen tabs. 409 or 422 with `records` names those tabs and reloads the
  preview; anything else shows the server's message. After a commit the trip lists, the trip
  map and each written trip are invalidated (`trips/cache.ts`), then the batch queries.
- **Map:** `SheetLayers` draws every tab's stops and legs (straight; great-circle for flights;
  legs with an unresolved end are left out), the tab picked with "Show on map" (`?tab=`)
  highlighted, labelled and fitted.
- **Report:** "Download report (CSV)" builds the CLI's CSV (`tab,row,column,severity,reason,
  message,hint`, column as "C (Place)") in the client and saves it through
  `platform/files.ts` `saveFile`.

### 28.14 As built (item 43g, applying a flagged sheet)

A re-import of a trip edited in the app only flags it (§28.9, rule 7). The flag's owner can now
apply the sheet's version, all of it, part of it or none of it (D-280).

- **Where:** `/review`'s "Changed since you confirmed" list (both shells). A trip-sheet flag has
  "Review the sheet's changes" instead of "Mark reviewed", which opens the panel in place. The
  trip page tells its owner when the trip has an open flag and links to `/review?trip=<id>`,
  which opens that trip's flags. `?flag=<id>` opens one flag.
- **The diff is computed again on every look** (`GET /review/flags/{id}/sheet`): the flag's
  parsed tab against the trip as it is now, in the preview's shape. Rows carry their
  `sheet_key`, and kept rows carry `stop_id` / `leg_id`. `leg_needs` lists the new stops each
  new or changed leg starts or ends at, and `unknown_people` lists names that match no person.
  A changed leg also shows the people the sheet would add to it (field `people`, now in the
  preview too), because a re-import only ever adds a leg's people. If the trip was saved after
  the flag was raised, `trip_changed` says so and the page says the list compares the sheet with
  the trip as it is now.
- **Picks:** trip fields one by one; people and tags to add, by name; new and changed stops and
  legs row by row (a changed row applies as a whole, because a row's times and zone go together);
  rows the sheet no longer has, ticked for removal one by one. Every change starts ticked and
  removals never do. Ticking a leg ticks the new stops it needs, and unticking such a stop unticks
  the leg. The server refuses a leg without its new stop (422 `stops`) and any pick the current
  diff doesn't offer (422 `unknown`). Unknown people are created only when "Create these people"
  is ticked (Q-20). Removal asks for confirmation first.
- **Apply** (`POST /review/flags/{id}/apply-sheet`): one savepoint under the sheet commit's
  per-user lock. It writes through the importer's own `Writer` (`travel.trips.services`,
  `in_app=False`, the API's policy checks, RLS as the caller) with only the picked rows. New legs
  are placed by departure time and the trip's existing leg order is kept, because the user may
  have set it. Saved routes are never recomputed (rule 5): only a flight leg whose airports
  change gets a new great-circle version, as in any leg edit. Contributed legs are never touched,
  and nothing is deleted unless ticked (rule 6).
- **Nothing picked** is "Keep the app's version", or "Done" when the trip already matches the
  sheet. It changes nothing on the trip.
- **Afterwards:**
  - The link's `last_record`, `applied_hash` and `applied_at` move to this sheet version, so
    importing the same sheet again is *identical*.
  - The trip's `edited_in_app_at` is set just after `applied_at`, so it still counts as edited in
    the app. A later *changed* sheet comes back to review instead of overwriting what the user
    kept.
  - The flag resolves, and so do older open flags from earlier imports of the same tab, which
    this sheet replaces. `needs_review` clears with the last open flag.
  - The flag's `details.applied` and an `accounts_auditlog` row (`trip_sheet_apply`, as the
    caller) record what was applied, what was declined and which flags were resolved.
- **Stale looks:** the apply sends the look's `trip_updated_at` as `seen`. Any save of the trip
  since then gets a 409 (`state: trip_changed`), and the panel says so and loads the new diff.
  These flags refuse with 409 instead of applying an outdated diff:
  - `newer_sheet`: a later committed import of the same key says something else, even if it is
    the version already applied. The flag points at the newer flag (`newer_flag_id`) and can be
    marked reviewed.
  - `resolved`: the flag is already resolved.
  - `gone`: the link no longer stands for this trip.
- **Who:** `policy.can_apply_sheet_version`, which means whoever may edit the trip's core fields
  *and* whose sheet it is. The parsed tab and link are their owner's raw history (own-only RLS),
  so in practice this is the trip's owner. The Admin, bob and carol get 404 and Viewers 403
  (permissions.md §6.3).
- **Code:** `travel/trips/sheet/apply.py` (`review`, `apply`, `newer_record`, `leg_needs`),
  `Selection` and `Writer.update(trip, only=…)` in `sheet/commit.py`, the endpoints in
  `trips/review_api.py`; frontend `review/SheetApply.tsx` and `review/sheetApply.ts`. e2e: the
  changed e2e sheet also adds a stop. The run follows the trip page's link to the flag, unticks
  the stop, applies the notes and checks the trip.

### 28.15 As built (item 47, the family trips check)

Adam is about to import about a hundred family trips (1987–2018) from a private document, owned
by him at first and then handed to his father's account with the Admin's direct owner change
(D-500). What they need, checked against the importer:

- **Travellers per trip and per leg** by name: the trip's People and each leg's People (only
  when they differ from the trip's). Now also by **nickname** (`person.nickname`, D-500); a name
  that fits two people is a problem, never a guess. Stops have no travellers of their own in the
  data model (a stop belongs to the trip; who was there follows the legs).
- **Date precision:** month and year existed; **approximate** dates are new (the markers in
  §28.3). Only the trip's Start and End take them: stop and leg times stay exact, day, month or
  year.
- **Vehicles by name:** the vehicle's nickname in the app (unchanged).
- **Stop kinds:** the four kinds plus everyday words (§28.4); a campground is lodging.
- **Free-text notes:** trip, stop and leg Notes (unchanged; private).
- **"Needs review" marker:** the trip block's Review field (§28.3) puts the trip on /review with
  the words written there; the trip page's banner covers it. A tag (Tags: `needs review`) still
  works too, as a filter on the trip list.
- Bigger gaps, not built here (NEXT-47.md): travellers on a stop, a campground kind of its own,
  approximate stop and leg times.

