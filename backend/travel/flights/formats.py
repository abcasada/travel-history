"""Flight-history exports from other apps (docs/design/flights.md "Other formats", D-380):
MyFlightRadar24 and Flighty CSV. A format only maps its columns onto the template's row shape;
everything after that (normalising, resolving codes by the flight date, problems and warnings,
grouping, dedupe) is the template importer's path, so a row from any source ends up as the same
`FlightRecord`.

Both formats are documented only by the apps' own help pages and sample files (confidence
medium, docs/research/reference-projects.md), so the readers are tolerant: headers are matched
after normalising, unknown columns are ignored, and a value that can't be understood becomes a
warning on the row rather than a failure of the file. Written from the format descriptions only
(no code from any AGPL or GPL project)."""

from __future__ import annotations

import csv
import datetime as dt
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from travel.history.models import ImportBatch

from . import normalize as n
from .template import Issue, ProcessedRow, process_row

MAX_ROWS = 50_000

MFR24 = ImportBatch.Kind.MYFLIGHTRADAR24.value
FLIGHTY = ImportBatch.Kind.FLIGHTY.value
TEMPLATE = ImportBatch.Kind.FLIGHTS_TEMPLATE.value

LABELS = {MFR24: "MyFlightRadar24", FLIGHTY: "Flighty", TEMPLATE: "flight template"}


class FormatError(ValueError):
    """The file isn't (or can't be read as) the chosen format; shown as the batch's error."""


def normalize_header(name: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (name or "").lower()).strip("_")


def detect_kind(header: Iterable[str | None]) -> str | None:
    """Which flight format a header row belongs to, else None. The same rules are mirrored in
    the imports page (frontend/src/imports/flightKinds.ts) for its auto-detection."""
    names = {normalize_header(name) for name in header}
    if {"from", "to"} <= names and names & {
        "take_off_scheduled",
        "take_off_actual",
        "gate_departure_scheduled",
        "gate_departure_actual",
        "diverted_to",
    }:
        return FLIGHTY
    if {"date", "from", "to"} <= names and names & {"flight_class", "flight_reason", "seat_number"}:
        return MFR24
    if {"date", "from", "to"} <= names:
        return TEMPLATE
    return None


@dataclass
class Source:
    """One row of an export, mapped onto template columns."""

    row_number: int
    raw: dict[str, Any]
    # Other readings of a cell to try when the first doesn't resolve (IATA, then ICAO ...).
    alternatives: dict[str, list[str]] = field(default_factory=dict)
    warnings: list[Issue] = field(default_factory=list)
    key: str = ""
    original_airline: str = ""


@dataclass
class Skipped:
    row: int
    date: str
    origin: str
    destination: str
    reason: str

    def as_dict(self) -> dict:
        return {
            "row": self.row,
            "date": self.date,
            "from": self.origin,
            "to": self.destination,
            "reason": self.reason,
        }


@dataclass
class ParsedFile:
    kind: str
    rows: list[ProcessedRow]
    skipped: list[Skipped]


def _records(
    handle, required: tuple[str, ...], kind: str
) -> tuple[list[str], list[tuple[int, dict]]]:
    reader = csv.reader(handle)
    try:
        header = [normalize_header(name) for name in next(reader)]
    except StopIteration:
        raise FormatError("the file is empty") from None
    missing = [column for column in required if column not in header]
    other = detect_kind(header)
    # The two exports share column names, so a Flighty file read as MyFlightRadar24 (or the
    # reverse) would parse into nonsense; the template's own header is no marker of either.
    if missing or (other and other not in (kind, TEMPLATE)):
        hint = (
            f"; it looks like a {LABELS[other]} file, so choose that format"
            if other and other != kind
            else ""
        )
        what = f"missing column(s) {', '.join(missing)}" if missing else "wrong columns"
        raise FormatError(f"not a {LABELS[kind]} export: {what}{hint}")
    records = []
    for number, cells in enumerate(reader, start=2):  # row 1 is the header
        if number - 1 > MAX_ROWS:
            raise FormatError(f"more than {MAX_ROWS} rows")
        if not any(cell.strip() for cell in cells):
            continue
        records.append((number, dict(zip(header, cells, strict=False))))
    return header, records


def _pick(record: dict, *names: str) -> str:
    for name in names:
        if (value := n.text(record.get(name))) != "":
            return value
    return ""


# --- MyFlightRadar24 ------------------------------------------------------------------------

# "Denver International Airport (DEN/KDEN)": MyFlightRadar24 writes IATA/ICAO in brackets, either
# half can be empty.
_PAIR = re.compile(r"\(\s*([A-Za-z0-9]{0,3})\s*/\s*([A-Za-z0-9]{0,4})\s*\)\s*$")
_SINGLE = re.compile(r"\(\s*([A-Za-z0-9]{2,4})\s*\)\s*$")

MFR24_CLASS = {
    "1": "economy",
    "2": "business",
    "3": "first",
    "4": "premium economy",
    "5": "private",
}
MFR24_SEAT = {"1": "window", "2": "middle", "3": "aisle"}
MFR24_REASON = {"1": "Leisure", "2": "Business", "3": "Crew"}  # 4 = other: nothing to record


def codes_in(value: str) -> list[str]:
    """Codes of a 'Name (IATA/ICAO)' cell in the order to try them: IATA first (the bundled
    date overrides are keyed by IATA, so a 1995 'DEN' is Stapleton), then ICAO. A cell without
    brackets is passed on as it is (a bare code, or a name the resolver may know)."""
    if m := _PAIR.search(value):
        found = [code.upper() for code in (m[1], m[2]) if code]
        return found or [value]
    if m := _SINGLE.search(value):
        return [m[1].upper()]
    return [value] if value else []


def _airline_codes(value: str) -> list[str]:
    """ICAO first for airlines (IATA codes are reused), then IATA, then the name."""
    if m := _PAIR.search(value):
        name = value[: m.start()].strip()
        found = [code.upper() for code in (m[2], m[1]) if code]
        return [*found, name] if name else found or [value]
    return [value] if value else []


def _aircraft_code(value: str) -> str:
    """'Boeing 737-800 (B738)' -> 'B738'; a name without brackets stays a name."""
    if m := re.search(r"\(\s*([A-Za-z0-9]{2,4})\s*\)\s*$", value):
        return m[1].upper()
    return value


def _word(table: dict[str, str], value: str) -> str:
    """A MyFlightRadar24 code number as its word; text that isn't a code number passes through
    (the normaliser reads it), a bare 0 means 'not set'."""
    if value in ("", "0"):
        return ""
    return table.get(value, value)


def mfr24_sources(handle) -> tuple[list[Source], list[Skipped]]:
    _, records = _records(handle, ("date", "from", "to"), MFR24)
    sources = []
    for number, rec in records:
        origin, destination = _pick(rec, "from"), _pick(rec, "to")
        origins, destinations = codes_in(origin), codes_in(destination)
        airline = _pick(rec, "airline")
        airlines = _airline_codes(airline)
        flight = _pick(rec, "flight_number", "flight")
        dep, arr = _time(_pick(rec, "dep_time")), _time(_pick(rec, "arr_time"))
        warnings = []
        for name, cell in (
            ("dep_time", _pick(rec, "dep_time")),
            ("arr_time", _pick(rec, "arr_time")),
        ):
            if cell and _time(cell) is None and not _is_unknown_time(cell):
                warnings.append(Issue(name, "bad_time", f"unrecognised time {cell!r}"))
        # 00:00:00 means "not known" in this export, so a real midnight departure is lost; the
        # arrival isn't derived from the duration (that needs both airports' zones).
        raw = {
            "date": _pick(rec, "date"),
            "dep_time": dep.strftime("%H:%M") if dep else "",
            "arr_time": arr.strftime("%H:%M") if arr and dep else "",
            "from": origins[0] if origins else "",
            "to": destinations[0] if destinations else "",
            "airline": airlines[0] if airlines else "",
            "flight_number": flight,
            "aircraft": _aircraft_code(_pick(rec, "aircraft")),
            "registration": _pick(rec, "registration"),
            "seat": _pick(rec, "seat_number", "seat"),
            "cabin_class": _word(MFR24_CLASS, _pick(rec, "flight_class")),
            "seat_type": _word(MFR24_SEAT, _pick(rec, "seat_type")),
            "purpose": _word(MFR24_REASON, _pick(rec, "flight_reason")),
            "notes": _pick(rec, "note", "notes"),
        }
        if arr and not dep:
            warnings.append(
                Issue("arr_time", "check", "arrival time ignored: there is no departure time")
            )
        sources.append(
            Source(
                number,
                raw,
                {"from": origins, "to": destinations, "airline": airlines},
                warnings,
                key=_key(MFR24, raw["date"], origin, destination, flight),
                original_airline=airline,
            )
        )
    return sources, []


def _is_unknown_time(cell: str) -> bool:
    return bool(re.fullmatch(r"0{1,2}:00(:00)?", cell.strip()))


def _time(cell: str) -> dt.time | None:
    """A time, or None for an empty cell, an unreadable one, or MyFlightRadar24's 00:00:00."""
    if not cell or _is_unknown_time(cell):
        return None
    try:
        return n.parse_time(cell)
    except n.ValueProblem:
        return None


def _key(kind: str, date: str, origin: str, destination: str, flight: str) -> str:
    """Re-import identity, with no time in it: times are what people add or correct later, and a
    changed time should update the record, not make a second flight."""
    flight = re.sub(r"\s+", "", flight).upper()
    return "|".join([kind, date, origin.upper(), destination.upper(), flight])


# --- Flighty --------------------------------------------------------------------------------

TRUE = {"true", "yes", "y", "1", "canceled", "cancelled"}
DEPARTURE = (
    "gate_departure_actual",
    "take_off_actual",
    "gate_departure_scheduled",
    "take_off_scheduled",
)
ARRIVAL = (
    "gate_arrival_actual",
    "landing_actual",
    "gate_arrival_scheduled",
    "landing_scheduled",
)
_LOCAL = re.compile(
    r"(\d{4}-\d{2}-\d{2})[T ](\d{1,2}:\d{2})(?::\d{2})?(?:\.\d+)?\s*(Z|[+-]\d{2}:?\d{2})?$"
)


def _when(record: dict, names: tuple[str, ...], warnings: list[Issue]) -> tuple[str, str]:
    """(date, time) of the first of these Flighty columns that has a value. They hold the
    airport's local wall-clock time, 'YYYY-MM-DDTHH:MM'; an offset after it is dropped (it is
    that airport's own). A time marked Z is UTC, which can't be shown as local without the
    airport's zone, so it is left out with a warning."""
    for name in names:
        cell = _pick(record, name)
        if not cell:
            continue
        m = _LOCAL.fullmatch(cell)
        if not m:
            warnings.append(Issue(name, "bad_time", f"unrecognised date and time {cell!r}"))
            continue
        if m[3] == "Z":
            warnings.append(Issue(name, "check", f"{cell!r} is in UTC; the local time is unknown"))
            continue
        return m[1], m[2].zfill(5)
    return "", ""


def flighty_sources(handle) -> tuple[list[Source], list[Skipped]]:
    _, records = _records(handle, ("from", "to"), FLIGHTY)
    sources, skipped = [], []
    for number, rec in records:
        origin, destination = _pick(rec, "from").upper(), _pick(rec, "to").upper()
        diverted = _pick(rec, "diverted_to").upper()
        warnings: list[Issue] = []
        dep_date, dep_time = _when(rec, DEPARTURE, warnings)
        arr_date, arr_time = _when(rec, ARRIVAL, warnings)
        date = _pick(rec, "date") or dep_date
        if _pick(rec, "canceled", "cancelled").lower() in TRUE:
            skipped.append(Skipped(number, date, origin, destination, "cancelled"))
            continue
        flight = _pick(rec, "flight", "flight_number")
        notes = _pick(rec, "notes")
        if diverted and diverted != destination:
            # The flight landed at the diverted-to airport, so that is where the traveller
            # arrived; the plan is kept in the notes.
            warnings.append(
                Issue("to", "check", f"diverted from {destination} to {diverted}; kept {diverted}")
            )
            notes = "; ".join(part for part in (notes, f"Diverted from {destination}") if part)
        raw = {
            "date": date,
            "dep_time": dep_time,
            "arr_time": arr_time,
            "arr_date": arr_date
            if arr_time and arr_date and arr_date != (date or dep_date)
            else "",
            "from": origin,
            "to": diverted or destination,
            "airline": _pick(rec, "airline"),
            "flight_number": flight,
            "aircraft": _aircraft_code(
                _pick(rec, "aircraft_type_name", "aircraft_type", "aircraft")
            ),
            "registration": _pick(rec, "tail_number", "registration"),
            "seat": _pick(rec, "seat"),
            "cabin_class": _pick(rec, "cabin_class"),
            "seat_type": _pick(rec, "seat_type"),
            "purpose": ""
            if _pick(rec, "flight_reason").lower() == "other"
            else _pick(rec, "flight_reason"),
            "notes": notes,
        }
        sources.append(
            Source(
                number,
                raw,
                {},
                warnings,
                key=_key(FLIGHTY, date, origin, destination, flight),
                original_airline=raw["airline"],
            )
        )
    return sources, skipped


# --- Shared ---------------------------------------------------------------------------------

READERS: dict[str, Callable[[Any], tuple[list[Source], list[Skipped]]]] = {
    MFR24: mfr24_sources,
    FLIGHTY: flighty_sources,
}


def build(source: Source) -> ProcessedRow:
    """Run a mapped row through the template's processing. A cell with other readings (an IATA
    and an ICAO code) is retried with the next one while its first reading has a problem; if
    none works the first reading's problem is the one reported."""
    choice = dict.fromkeys(source.alternatives, 0)

    def attempt() -> ProcessedRow:
        raw = dict(source.raw)
        for name, options in source.alternatives.items():
            if options:
                raw[name] = options[choice[name]]
        return process_row(raw, source.row_number)

    def failed(row: ProcessedRow, name: str) -> bool:
        return any(p.field == name for p in row.problems)

    row = attempt()
    for name, options in source.alternatives.items():
        while failed(row, name) and choice[name] + 1 < len(options):
            choice[name] += 1
            row = attempt()
        if failed(row, name) and choice[name]:
            choice[name] = 0
            row = attempt()
    if row.fields["airline"] is None and source.original_airline:
        row.values["airline"] = row.fields["airline_text"] = source.original_airline[:200]
    row.warnings += source.warnings
    row.key = source.key
    _tidy_flight_number(row, source.raw.get("flight_number"))
    return row


def _tidy_flight_number(row: ProcessedRow, given) -> None:
    """A bare number gets its airline's IATA prefix, so it matches the same flight written
    'UA1234' elsewhere; a number whose prefix names another airline is a codeshare."""
    airline, number = row.fields["airline"], row.fields["flight_number"]
    if airline is None or not number:
        return
    prefix, _ = n.split_flight_number(given)
    if not prefix and airline.iata and number[0].isdigit():
        row.values["flight_number"] = row.fields["flight_number"] = f"{airline.iata}{number}"[:16]
    elif prefix and prefix not in (airline.iata, airline.icao):
        row.warnings.append(
            Issue(
                "flight_number",
                "check",
                f"flight number {number} doesn't start with {airline.name}'s code "
                f"({airline.iata or airline.icao}): a codeshare?",
            )
        )


def read(kind: str, handle) -> ParsedFile:
    sources, skipped = READERS[kind](handle)
    return ParsedFile(kind, [build(source) for source in sources], skipped)
