# Flights

Moved from PLAN.md §12 on 2026-11-10. Section numbers (§N.M) are kept so references
like "PLAN.md §N" still resolve; the section map in PLAN.md says which file holds each §.

## 12. Flights

### 12.1 Reference data

- **Airports:** OurAirports `airports.csv` (public domain, updated daily; 86k rows including
  13.6k `closed`). Closed airports have an **empty** `iata_code`; former codes survive only in
  `keywords` (e.g. Denver Stapleton "DEN", Berlin Tegel "TXL", Kai Tak "HKG"). The loader parses
  3-letter tokens from `keywords` into `airport_code_history` candidates.
- **Airlines / aircraft:** OpenFlights `airlines.dat` (6.2k rows; 4.9k inactive) and `planes.dat`
  (246 types), ODbL — attribution "Airline and aircraft data: OpenFlights.org (ODbL)" on the
  About page. The data is stale (last updated 2017/2019) and IATA airline codes are reused
  (PA, TW…), so matching uses the flight date and prefers ICAO codes; unmatched airlines become
  user-confirmed manual entries.

### 12.2 Code resolution by date

`resolve_airport(code, flight_date)` (`travel/flights/resolve.py`): (1) manual override in
`airport_code_history`, then the bundled overrides (`geo/data/airport_code_overrides.csv`, source
`bundled`);
(2) an active airport with that IATA/ICAO code whose known service period covers the date;
(3) a closed airport whose `keywords` list the code and whose closure is after the date (closure
dates entered manually where known); (4) otherwise flagged for the user. Same idea for airlines:
ICAO first, then IATA among airlines plausible at that date, else flagged.

Details settled in D-88: an override for a code excludes that airport (or airline) at dates
outside its period, so `BER` in 2015 doesn't resolve to the 2020 airport. A closed airport with a
known closure on or after the date beats an active one only through an override; otherwise both
fitting is ambiguous. A closed airport with an unknown closure resolves only when nothing else
fits, with a warning. Partial dates must fit wholly inside one period. Text without a code may
match one scheduled-service airport by city or name (warning). Airline candidates prefer full
ICAO+IATA codes, active airlines for flights after the OpenFlights snapshot (2017-02-02), and the
flight-number prefix; reused IATA codes have dated rows in `airline_code_history` (bundled
`geo/data/airline_code_overrides.csv`). Aircraft: ICAO type, IATA type, then name; never blocks.

### 12.3 Template and conversion

- **Import template** (`docs/flights/template.csv`, guide in `docs/flights/README.md`): `trip_key` (optional), `date` (YYYY-MM-DD,
  or YYYY-MM / YYYY for partial dates), `dep_time`, `arr_time` (local, optional), `arr_date`
  (optional), `from`, `to` (IATA or ICAO), `airline` (name or code), `flight_number`,
  `aircraft` (type code or name), `registration`, `seat`, `cabin_class`, `seat_type`, `purpose`,
  `notes`, `participants` (`;`-separated names).
- **Conversion script** `./dev manage flights_convert data/private/<file>` reads Adam's
  spreadsheet (CSV/XLSX), maps its columns to the template (mapping saved in a small YAML next to
  it in `data/private/`), and writes a converted CSV plus a report of rows it could not match
  (unknown airport, ambiguous code, unknown airline, bad date). Until the real file exists, it
  is tested against the synthetic `backend/tests/fixtures/flights/flights_synthetic.csv` (with
  small reference-data subsets next to it). `./dev` mounts `data/private` (and
  `data/fixtures`, read-only) into the tools container at `/data`.
- **Import (D-88):** `./dev manage flights_import <email> <template.csv>` (or an upload with kind
  `flights_template`) archives the file as the user's raw file and runs the `flights_template`
  importer: one `flight_record` per row, the user's raw history under own-only RLS, with what
  each code resolved to and the problems/warnings. Re-imports match rows by a key over date,
  airports, airline, flight number and departure time plus the occurrence number, skip identical
  rows, update changed ones and never delete absent ones. Milestone 3.3 groups the records into
  trips and legs.
- **Status (2026-11-18):** 3.1 and 3.2 built on synthetic data (work-order item 10). Loaded:
  OurAirports `airports.csv` at commit 845fd12 (2026-11-17, 86,371 rows), OpenFlights
  `airlines.dat` at 5d623a6 (2017-02-02, 6,161 rows) and `planes.dat` at 4847887 (2019-05-07, 246
  rows), each checked against a pinned SHA-256; `--latest` follows the default branch. Bundled
  overrides: DEN, HKG, MUC, TXL, BER, FBU (airports), PA, TW (airlines).
- **Other formats** (phase 3.5): MyFlightRadar24 and Flighty are built (below, D-380);
  App in the Air, TripIt (ICS), JetLog and byAir wait until Adam says he used them. All are
  reimplemented from the specs in `docs/research/reference-projects.md`, never from the other
  projects' code.

**Built (item 46a-1, 2026-12-13, D-380; synthetic data).** `travel/flights/formats.py` maps one
CSV row of an export onto the template's columns and hands it to `template.process_row`, so
resolvers (by flight date), problems and warnings, the unmatched report, `store()` (new,
changed, identical; absent rows kept), grouping, arcs and dedupe are the template importer's,
not copies. `importer.import_rows` is the shared tail; the kinds `myflightradar24` and `flighty`
register `import_flight_export`. The formats are documented only by the apps' help pages and
samples (medium confidence), so readers match headers after normalising (lower case, runs of
other characters to `_`), ignore unknown columns and turn a cell they can't read into a row
warning, never a failed file. A file of the other format (the two share `date`, `from`, `to`) or
missing a required column fails the batch with a reason naming the likely right format.

- **Choosing the format:** on `/app/imports` ("Import flights from an app") the user picks the
  format or leaves "Detect from the file"; the page reads the header row and `detect_kind`
  (mirrored in `frontend/src/imports/flightKinds.ts`) decides: Flighty needs `from`, `to` and a
  Flighty-only column (take-off or gate times, `diverted_to`); MyFlightRadar24 needs `date`,
  `from`, `to` and one of `flight_class`, `flight_reason`, `seat_number`; any other file with
  `date`, `from`, `to` is the template. `flights_import <email> <file> [--kind ...]` detects the
  same way. No API change: uploads already accept these kinds.
- **Re-import identity:** `ProcessedRow.key` = format, date, the file's own from/to codes and
  flight number, plus the occurrence number; no times and no airline in it, because times are
  what users fill in or correct later and a changed time should update the flight, not add a
  second one. Identical files are recognised by hash (duplicate); a newer export updates changed
  records, adds new ones and never deletes; a changed record flags its confirmed trip
  `source_changed` and never changes a leg (rules 6 and 7), but only a trip the importer owns:
  after a transfer or a join the record is counted as "no longer your trip" instead, and its
  link stays (D-400). The same flight imported from two
  formats stays two records but meets one leg: grouping matches a record to an existing leg by
  airports, local date and flight number.
- **MyFlightRadar24 mapping** (`date, flight_number, from, to, dep_time, arr_time, duration,
  airline, aircraft, registration, seat_number, seat_type, flight_class, flight_reason, note`,
  trailing id columns ignored). Airports and airlines are "Name (IATA/ICAO)" with either half
  possibly empty. Airports try IATA, then ICAO (IATA first so a 1995 "DEN" goes through the
  bundled date overrides to Stapleton); airlines try ICAO, then IATA, then the name (IATA codes
  are reused). Each later reading is tried only while the earlier one has a problem, and the
  first reading's problem is reported if none resolves. Aircraft use the code in brackets, else
  the name. `00:00:00` is "unknown" (so a real midnight departure is lost); an arrival is kept
  only with a departure, and is **not** derived from `duration` (that needs both airports'
  zones; grouping estimates the end of a flight without one). Numbers: seat type 1 window, 2
  middle, 3 aisle; class 1 economy, 2 business, 3 first, 4 premium economy, 5 private (warns:
  cabin "other"); reason 1 leisure, 2 business, 3 crew, 4 other (no purpose); 0 or empty is
  "not set". Dates may be `YYYY`, `YYYY-MM` or `YYYY-MM-DD`.
- **Flighty mapping** (`Date, Airline, Flight, From, To, terminals and gates, Canceled, Diverted
  To, Gate Departure/Take off/Landing/Gate Arrival (Scheduled/Actual), Aircraft Type Name, Tail
  Number, PNR, Seat, Seat Type, Cabin Class, Flight Reason, Notes`). Times are local wall-clock
  `YYYY-MM-DDTHH:MM` (an offset after them is the airport's own and dropped; a `Z` time is UTC
  and is left out with a warning). Departure = gate departure actual, else take-off actual,
  else the scheduled ones; arrival = gate arrival actual, else landing actual, else scheduled;
  an arrival on another date fills `arr_date`. The flight date is the `Date` cell, else the
  departure's date. A bare flight number gets its airline's IATA prefix once the airline has
  resolved ("UA1234", so it meets legs written that way). **Cancelled** flights (`Canceled`
  true/yes/1) are not flights taken: they are skipped and listed in the summary
  (`skipped_rows`), never imported. **Diverted:** the flight landed at `Diverted To`, so that is
  the destination (warning, and "Diverted from X" added to the notes). Future flights are kept
  like the template's (they become private candidates). PNR, terminals and gates are not
  imported (a booking code is a secret and the others have no field); the raw file keeps them.
- **Codeshares:** a flight number whose prefix isn't the resolved airline's IATA or ICAO code
  gets a warning ("a codeshare?"); the airline stays the one the export names.
- **Exporting:** MyFlightRadar24 (profile, Settings, Export as CSV) and Flighty (Settings,
  Export flights) steps are on the imports page and in docs/flights/README.md; neither app's
  export formats are documented publicly, so the first real file may show a column this reader
  doesn't know: the rows then import with warnings, and the mapping is one small function each.

### 12.4 Geometry, grouping, dedupe

- Route kind `great_circle`: 128 points along the geodesic (`ST_Segmentize` on geography),
  **split at ±180°** into a MultiLineString for storage and stats; for display, the frontend
  unwraps longitudes past ±180 so MapLibre draws one continuous arc (§26).
- Distance = great-circle distance between the two airports.
- **Grouping:** rows sharing a `trip_key` form one trip. Otherwise auto-group: consecutive flights
  where the next departs from the previous arrival airport within 36 h (connections) form one
  journey; an outbound journey and a later return to the origin within 60 days form one trip
  candidate; all auto-groups go to the review queue.
- **Dedupe vs Timeline:** a Timeline `FLYING` activity overlapping a flight's time window (±2 h)
  with endpoints ≤ 30 km from the airports is linked to that flight leg instead of creating a
  second leg.

**Built (item 11, 2026-12-06, D-123; synthetic data).** `travel/flights/grouping.py` (matching,
grouping, candidates), `travel/flights/dedupe.py` (FLYING segments), `travel/trips/great_circle.py`
(arcs), `travel/trips/candidates.py` (confirm, split, reject; reused by item 19). Details that
the outline above leaves open:

- Each record gets one `flight_link` (own-only RLS) to the leg standing for it. Before grouping,
  a record matches an existing flight leg of the owner's trips (same airports and local date,
  same flight number when both have one), such as a trip-spreadsheet leg; the leg keeps its
  values. A link without a leg (deleted leg, rejected candidate) keeps the record out of later
  runs.
- A shared `trip_key` makes a confirmed trip (or joins the trip an earlier run made for that key,
  or the trip a spreadsheet key of the same name stands for). Auto-groups are private
  candidates (status `candidate`) until reviewed on `/flights`. Month- or year-precision rows
  become single-flight candidates.
- Arcs: 128 points from `ST_LineInterpolatePoints` on geography (`ST_Segmentize` on geography
  halves recursively and gives 129). Every flight leg with two airports gets one, whatever
  made the leg; new airports insert a new version; other route kinds are kept.
- A changed re-imported record flags its trip (`source_changed`); it never changes the leg.
  Only the importer's own trips are flagged; records and flags commit in one transaction (D-400).
- Dedupe runs after grouping and after every Timeline import. Trip detection must skip segments
  already in a leg's `source_segments`.
