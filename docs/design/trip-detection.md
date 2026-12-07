# Trip auto-detection

Moved from PLAN.md §11 on 2026-11-10. Section numbers (§N.M) are kept so references
like "PLAN.md §N" still resolve; the section map in PLAN.md says which file holds each §.

## 11. Trip auto-detection

Per user; every threshold is a per-user preference.

| Setting | Default |
|---|---|
| home radius | 805 m (≈ 0.5 mi) |
| day-trip minimum distance from home | 80.5 km (50 mi) |
| day-trip minimum duration | 3 h |
| night window | 01:00–05:00 local |
| stay point: distance / time | 200 m / 20 min |
| minimum mode-segment duration | 3 min |

Algorithm:

1. **Home reference** for each moment = the person's confirmed home periods (or long stays,
   which count as "home" for detection while active).
2. **Overnight trips:** any night whose night location (§10.1) is farther than the home radius
   from home. Consecutive away nights merge into one trip. The trip starts at the last departure
   from home before the first away night and ends at the first return after the last one.
3. **Long day trips:** outings that leave the home radius and return the same day without an
   away night, with max distance ≥ 50 mi and duration ≥ 3 h.
4. Everything else stays raw history; any outing can be promoted to a trip manually.
5. **Segments inside a trip:** use Google's semantic segments where present (activity type →
   mode; visits → stops). Otherwise from raw points: stay-point detection (distance/time
   thresholds), then speed-based mode guesses on the moves between stays:
   - median speed over a 2-min window: < 2.5 m/s walk; 2.5–55 m/s drive (train/bus/boat only by
     user correction or Google's activity type); > 55 m/s or a jump > 100 km across a point gap
     → flight;
   - a mode change must persist ≥ 3 min; shorter blips are absorbed into the surrounding segment.
   Multiple mode segments per trip are normal (walk–drive–flight–drive–walk).
6. **Legs** split at mode changes (and at stays of ≥ 2 h). Flying legs are matched to imported
   flights by time overlap and departure/arrival airport proximity (≤ 30 km); matched flights
   supply airline/flight number and the great-circle route.
7. **Drive legs** are map-matched with Valhalla `trace_route` → route kind `map_matched`.
8. Candidates get a fingerprint `hash(owner, start rounded to 1 h, end rounded to 1 h)`; candidates
   matching a `rejected_candidate` (or overlapping a confirmed/locked trip) are dropped.
9. Detection re-runs only touch unlocked candidates in affected ranges.

**Review queue** (desktop, keyboard-driven): accept / merge with neighbor / split at a point /
reject, then bulk tag and set purpose. Accepting confirms and locks the trip. Built in item 19
(§11.11).

### 11.10 As built (work-order item 18, D-200)

Code: `travel/history/trip_detection.py` (what is a trip: home reference, excursions, nights,
pieces, legs and stops, fingerprints), `travel/trips/detected.py` (the run and writing candidates,
`run(owner_id, first, last)`), `travel/flights/matching.py` (step 6), `travel/trips/candidates.py`
(confirm, reject, split, merge for every kind of candidate), `travel/trips/review_api.py`
(`/review/*`, api.md §17). Evidence per detected trip lives in `trips_tripdetection` (own-only).

**Where it differs from the steps above, or fills in what they leave open:**

1. *Home reference*: only the user's own person's **confirmed** homes and long stays with a pin
   (D-160). A period counts from 00:00 local on its first night to 00:00 two days after its last
   night, so on a move day both homes are home. Days without one aren't detected; the run
   reports `no_home_reference`.
2. *Excursions*: samples are points (accuracy ≤ 250 m) and the ends of current level-0 Timeline
   visits and activities. A trip starts at the last home sample before the first away one (at
   most 30 min earlier) and ends at the first sample of a **return**: home samples spanning the
   stay-point time (20 min), or followed by that long without an away sample. Passing home on
   the highway doesn't end a trip; a silence over 72 h does (end unknown, `evidence.end = gap`).
3. *Nights*: located as §10.3 locates them (`home_detection.locate_night`, in the zone where the
   person was). Unlocated nights count as away when the last sample before and the first after
   the window are both at least the day-trip distance from home; otherwise unknown. A night
   located at home cuts the excursion there.
4. *Day trips* (no away night): the parts between unknown nights, each measured by its own
   samples, at ≥ 80.5 km and ≥ 3 h; a part from one home to a different one is a transfer, not
   a trip.
5. *Pieces*: visits of at least the stay time are stops (`lodging` when they hold a night's
   middle, else `visit`; places reused by Google place id or within 50 m, else new and named
   offline, D-170); Google activity types map to modes (car, taxi, motorcycle → drive; bus;
   train, subway, tram → train; ferry, sailing → boat; walking, running, hiking → walk; cycling →
   other; unknown → speed). FLYING segments a flight leg already holds make no leg of their own.
6. *Legs*: split at mode changes and stays ≥ 2 h; shorter stays are stops on the leg. Each new leg
   gets route version 1 of kind `gps` from the history's points (or the activities' ends): drive
   legs keep it until item 24 map-matches them after confirmation (`detected.after_confirm` is
   the hook; `MAP_MATCH_MODES`). Flight legs get the nearest airports with an IATA code within
   30 km and so a great-circle arc. A matched flight record supplies airports, airline, number,
   aircraft, seat, cabin and notes (times stay the history's) and a `detected` flight link.
7. *Fingerprint* as step 8. The trip's dates are the local dates of its start and end.

**Re-runs (step 9) and rule 7.** A run works on the affected days (all history for the nightly
job; the days an import added; the old ∪ new range of a changed confirmed home or long stay)
widened to the excursions and candidates reaching into them (±45 days, more while an excursion is
cut). Trips fall into three groups:

- *Replaceable* (unreviewed detected candidates, never edited): same fingerprint → kept (same
  id); rebuilt in place only when the content hash changed (flight-record legs kept); removed
  when nothing detects them any more (their flight records are released and regrouped).
- *Absorbable* (unedited flight candidates, D-123): their flight legs inside a detected trip
  move into it with routes and links; an emptied one is deleted.
- *Protected* (everything else: confirmed and locked trips, edited, split or merged candidates):
  an overlapping detection (by date) is dropped; one that detection made gets one
  `source_changed` review flag per change of the raw history in its range (source hash), and
  none while another source flag is still open. Nothing else about it changes, and the database
  refuses it anyway: detection writes under the `detection` system context, whose triggers
  reject changes to protected trips and their parts (permissions.md §6.4).

Rejected fingerprints are dropped. Confirming locks; splitting and merging are in-app edits and
remember the replaced guess's fingerprint as rejected. Absence from a re-import deletes nothing
(rule 6: the importers never delete raw history, and detection never writes it); saved routes
are never recomputed (rule 5: a rebuilt candidate's legs are new legs with their own version 1).

**Runs.** Job `trip_detection` (04:07 UTC, Admins and Members, each as themselves); the task
`history.detect_trips` (one at a time per user) after Timeline and GPX imports, after flight
imports that made candidates, and after the user's own confirmed home or long-stay changes;
`POST /review/detect`; `./dev manage detect_trips [--user] [--from] [--to]`. Each run writes a
`detection_run` row (settings and counts only). Nothing logs a place, a date or a coordinate.

**Settings** (the table above) come from the preference `trip_detection` (`PUT
/preferences/trip_detection`), each value checked against a sane range; others stay defaults.

**Scale** (D-200; lane 2, Xeon W3565): a synthetic 12-year history a little larger than the real
dev data (`tests/scale/trip_scale.py`: 217,095 points, 55,008 Timeline segments, three confirmed
homes and a long stay, 101 overnight trips and 171 day trips seeded). Every seeded trip was found
(272 candidates, 1,123 legs, 5,029 stops) and nothing else. The first run, which creates them all
(places reverse geocoded once), takes 153 s; a second run changes nothing in 15.4 s; a 30-day
range run (what an import or a home change triggers) 0.9 s. Peak Python allocations 19 MiB
(points are fetched 60 days at a time); the process's peak RSS didn't grow (237 MiB).

### 11.11 The review queue as built (work-order item 19, D-230)

Code: `frontend/src/review/` (`ReviewPage` at `/review`, `ReviewLayers` the map preview, `queue.ts`
the cursor/merge/split rules, `evidence.ts` the words, `paths.ts` the URL state). It uses item 18's
API unchanged (`/review/*`, api.md §17); no backend change except `e2e_cleanup` (below).

- **The queue:** every candidate of the caller (detected, grouped from flights, merged), oldest
  first, up to 500; `?source=flight_import` narrows it (the flights page links there: its own
  suggestion list was folded in). The candidate under the cursor (`?id=`) is expanded: source,
  evidence in plain words (nights away and how they were known, farthest distance in the user's
  unit, departure and return or why they're guesses, a move, legs from Timeline or points,
  flights matched or absorbed, split or merged by the user), legs with split points, stops. The
  desktop map draws it in mode colours with its queue neighbours in grey and fits it.
- **Actions** (keys in ui.md §18.4, each also a button): accept = confirm + lock; reject asks
  first (a second `r`, Enter or the button); merge with the previous or next candidate (the
  server's neighbours, earlier one first), refused at either end; split after a leg (refused in
  the client for one leg, the server's refusals shown as it words them: notes, photos, tracks or
  contributed legs). Trips accepted on a visit collect in "Accepted here", where the trip list's
  bulk bar tags them or sets their purpose (`t`, `u`, `1`-`7`). No undo (`z`): nothing in the
  API reverses an action; reject asks, merge and split undo each other.
- **Flags** (rule 7) are listed above the queue ("Changed since you confirmed") with what
  changed: a trip sheet's diff, re-imported flight records, changed history. "Mark reviewed"
  resolves one. A trip sheet's flag has "Review the sheet's changes" instead, which applies all,
  some or none of the sheet's version (item 43g, trip-sheet.md §28.14, D-280). `?flag=` and
  `?trip=` open flags, and the trip page links its owner there.
- **Detect again** queues a run over all history and polls the queue for two minutes. Without a
  confirmed home or long stay with a pin the page says nothing will be found and links to Homes.
- **Phones:** the same page under the History tab (linked from the History page), map hidden.
- **e2e:** `e2e/fixtures/timeline-trips-synthetic.json` (two road trips in June 2019 around an
  invented home) plus a home made through the API; the run accepts one with `a`, rejects the
  other with `r r`, and resolves a flag made by importing a changed copy of the e2e trip sheet
  after an in-app edit. `e2e_cleanup <sha256>` forgets rejections inside that fixture's time span
  for the account that imported it, so every run sees both candidates.

### 11.12 Settings, suggestions and cleanup as built (work-order item 22, D-250)

- **Settings UI.** "Detection settings" on `/review` (a disclosure under "Detect again"): the six
  numbers of the table above and the night window, with plain-language labels, the default under
  each, and distances in the user's unit (miles and feet, or metres and kilometres; a value left
  as shown keeps its exact stored number). The form checks the server's ranges
  (`trip_detection.BOUNDS`, sent by `GET /review/settings`) and the night window (start before
  end, no crossing midnight); `PUT /review/settings` checks again strictly
  (`trip_detection.validate_settings`: unknown keys, wrong types, out of range: 422, nothing
  saved) and queues detection over all history. Unreviewed candidates are rebuilt or removed
  under the new settings; confirmed, locked and edited trips never change (rule 7, the database
  guard). `PUT /preferences/trip_detection` still works and stays lenient (`parse_settings`).
- **Suggestions on a hand-made trip.** A detection overlapping (by date) a protected trip was
  dropped. Now, when every trip it overlaps is **confirmed, not made by detection** (no
  `trips_tripdetection`: typed, from a sheet, from flights) and none has a leg with exact times
  inside the detection's time, it becomes a candidate whose evidence lists those trips
  (`suggested_for`). The queue shows "Overlaps your trip …" with **Add to "…"** (Shift+A): its
  legs (with their routes) and stops are copied after the trip's own, participants joined,
  dates only widened, the trip marked edited in the app; the candidate is deleted and its
  fingerprint remembered as rejected. Accept still makes it a trip of its own; Reject forgets it.
  Overlapping a detected or timed trip still drops it (`skipped_overlap`); run summaries count
  `suggested`.
- **Unused places.** Places detection makes are marked (`Place.made_by_detection`, trips 0011;
  existing `timeline` places backfilled, existing `geocoded` ones can't be told from a user's
  unnamed place and stay). After a reject, and at the end of every run (rebuilt and removed
  candidates), marked places no stop uses are deleted (`detected.drop_unused_places`); a
  user's or a sheet's place never is. A detection place the user reused on a stop of their own
  stays while that stop does.
- **Algorithm** `trips-v2` (the suggestion rule): the first run after deploying rebuilds every
  unreviewed candidate once, in place (same ids).
- **Defaults unchanged.** The synthetic scale history (§11.10: every seeded trip found, nothing
  else) and the new suggestion and comparison fixtures give no reason to move a threshold;
  tuning needs Adam's real history (his review). The fixed rules NEXT.md lists (20 min at home
  to return, departure ≤ 30 min before the first away sample, a 72 h silence ends a trip,
  unlocated nights, walk < 2.5 m/s) stay fixed: they're checked on real data first, then
  exposed if they need to differ per person.
