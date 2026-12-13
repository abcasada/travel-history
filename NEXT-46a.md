# NEXT-46a (item 46a-1: MyFlightRadar24 + Flighty importers)

Branch `item/46a`, lane 1. Decision D-380 (take the next free number at merge).

## Built

- `backend/travel/flights/formats.py`: readers for both CSV exports; each row is mapped onto the template's columns and run through `template.process_row` (so resolvers by date, problems/warnings, report, `store()`, grouping, arcs and dedupe are unchanged). `detect_kind(header)` is the auto-detection; `FormatError` fails the batch with a reason (wrong format hint).
- `importer.import_rows` is the shared tail (store, flag changed, group, summary); `import_flight_export` is registered for kinds `myflightradar24` and `flighty`. Summary adds `format`, `skipped`, `skipped_rows` (cancelled Flighty flights).
- `ProcessedRow.key` (new, optional): re-import identity without times or airline for these formats.
- `flights_import --kind auto|flights_template|myflightradar24|flighty` (auto by header).
- Frontend: `imports/FlightImports.tsx` (format select with "Detect from the file", upload, list of flight imports with outcome), `imports/flightKinds.ts` (+ tests; mirrors `detect_kind`). No API change, no migration, no OpenAPI change.
- Fixtures: `backend/tests/fixtures/flights/mfr24_synthetic.csv`, `flighty_synthetic.csv` (SYNTHETIC in notes; awkward rows).
- Tests: `backend/tests/test_flight_formats.py` (parsers, import, idempotent re-import, confirmed trip flagged not changed, upload API, CLI), Vitest in `ImportsPage.test.tsx` and `flightKinds.test.ts`; e2e checks the picker lists both apps (no upload, to leave no data behind).
- Docs: flights.md §12.3 "Other formats" (per-format mapping and assumptions), phases 3.5, PLAN decision line, decisions D-380, docs/flights/README.md (export steps), frontend-patterns.

## Assumptions to check with a real export (medium-confidence formats)

- MyFlightRadar24: exact header names, `00:00:00` = unknown, numeric seat/class/reason codes, "Name (IATA/ICAO)" cells. Arrival is not derived from `duration`.
- Flighty: column names (`Canceled`, `Diverted To`, the Scheduled/Actual time columns), local `YYYY-MM-DDTHH:MM` values, `Airline` as ICAO or IATA, `Flight` as a bare number or with prefix. PNR/terminals/gates ignored by choice.
- The same flight imported from both apps makes two records but one leg (grouping matches by airports, local date and flight number).

## Left for later (46a is split)

App in the Air, TripIt ICS, JetLog, byAir: only once Adam says he used them. Each is a `*_sources` function in `formats.py` plus a `detect_kind` rule and fixtures.
