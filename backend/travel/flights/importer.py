"""Importer for the flight template (ImportBatch kind `flights_template`, PLAN.md §12.3).

Runs in the worker as the batch owner. Each template row becomes or updates one FlightRecord of
the owner; rows that can't be resolved are kept with their reasons (the unmatched report), so a
later reference-data fix and a re-run resolves them. Re-imports never delete records that are
absent from the newer file (CLAUDE.md rule 6).
"""

from __future__ import annotations

import csv
import hashlib
import io
from collections import Counter
from itertools import islice

from django.db.models import Max, Min
from django.utils import timezone

from travel.accounts.models import User
from travel.core.rls import rls_context
from travel.history import importers, rawstore
from travel.history.models import ImportBatch

from . import formats, grouping
from .models import FlightRecord
from .template import COLUMNS, REQUIRED, ProcessedRow, process_row, row_keys

CHUNK = 500
MAX_ROWS = formats.MAX_ROWS
REPORT_ROWS = 200


class TemplateError(ValueError):
    pass


def read_template(handle: io.TextIOBase) -> list[ProcessedRow]:
    reader = csv.DictReader(handle)
    header = [(name or "").strip().lower() for name in reader.fieldnames or []]
    missing = [column for column in REQUIRED if column not in header]
    if missing:
        raise TemplateError(
            "not a flight template: missing column(s) "
            + ", ".join(missing)
            + " (convert the spreadsheet with flights_convert first)"
        )
    reader.fieldnames = header
    rows = []
    for number, raw in enumerate(reader, start=2):  # row 1 is the header
        if number - 1 > MAX_ROWS:
            raise TemplateError(f"more than {MAX_ROWS} rows")
        if not any((value or "").strip() for value in raw.values() if isinstance(value, str)):
            continue
        rows.append(process_row({k: raw.get(k) for k in COLUMNS}, number))
    return rows


def _signature(row: ProcessedRow) -> str:
    """Values plus what they resolved to: a reference-data update that changes a resolution
    makes the row 'changed' on a re-run."""
    f = row.fields
    resolved = [
        getattr(f[key], "pk", None)
        for key in ("origin_airport", "destination_airport", "airline", "aircraft_type")
    ]
    extra = f"{resolved}|{[p.reason for p in row.problems]}|{len(row.warnings)}"
    return hashlib.sha256((row.content_hash() + extra).encode()).hexdigest()


def _record_values(row: ProcessedRow, batch_id: int) -> dict:
    return {
        **row.fields,
        "import_batch_id": batch_id,
        "row_number": row.row_number,
        "status": FlightRecord.Status.RESOLVED if row.ok else FlightRecord.Status.UNMATCHED,
        "problems": [issue.as_dict() for issue in row.problems],
        "warnings": [issue.as_dict() for issue in row.warnings],
    }


def store(
    owner_id: int, batch_id: int, rows: list[ProcessedRow], changed: list[int] | None = None
) -> Counter:
    """Create or update the owner's records; ids of updated ones go into `changed`."""
    counts: Counter = Counter()
    keyed = list(zip(row_keys(rows), rows, strict=True))
    iterator = iter(keyed)
    while chunk := list(islice(iterator, CHUNK)):
        with rls_context(owner_id):
            existing = {
                record.row_key: record
                for record in FlightRecord.objects.filter(
                    owner_id=owner_id, row_key__in=[key for key, _ in chunk]
                )
            }
            for key, row in chunk:
                signature = _signature(row)
                record = existing.get(key)
                if record is None:
                    FlightRecord.objects.create(
                        owner_id=owner_id,
                        row_key=key,
                        content_hash=signature,
                        **_record_values(row, batch_id),
                    )
                    counts["new"] += 1
                elif record.content_hash == signature:
                    counts["identical"] += 1
                else:
                    for name, value in _record_values(row, batch_id).items():
                        setattr(record, name, value)
                    record.content_hash = signature
                    record.save()
                    counts["changed"] += 1
                    if changed is not None:
                        changed.append(record.pk)
    return counts


def summarize(rows: list[ProcessedRow]) -> dict:
    reasons: Counter = Counter(p.reason for row in rows for p in row.problems)
    unmatched = [row for row in rows if not row.ok]
    return {
        "rows": len(rows),
        "resolved": len(rows) - len(unmatched),
        "unmatched": len(unmatched),
        "with_warnings": sum(1 for row in rows if row.warnings),
        "problems_by_reason": dict(reasons),
        "unmatched_rows": [
            {
                "row": row.row_number,
                "date": row.values["date"],
                "from": row.values["from"],
                "to": row.values["to"],
                "problems": [p.as_dict() for p in row.problems],
            }
            for row in unmatched[:REPORT_ROWS]
        ],
    }


def import_rows(
    batch: ImportBatch, rows: list[ProcessedRow], skipped: list[formats.Skipped] | None = None
) -> dict:
    """Store the rows, group them and build the batch summary: the part every flight format
    shares, whatever file the rows came from."""
    changed: list[int] = []
    # One transaction for the records and their flags: if flagging or grouping fails, nothing is
    # stored, so the job's retry (or the next import) still sees the changed rows and raises the
    # rule-7 flags instead of finding them identical (delta review D-2).
    with rls_context(batch.owner_id):
        counts = store(batch.owner_id, batch.pk, rows, changed)
        # Milestone 3.3: the new records become legs of trips and candidates right away, so the
        # flights show on the map; changed ones flag their trips (rule 7).
        flagged, not_yours = grouping.flag_changed(batch.owner_id, changed, batch.pk)
        owner = User.objects.get(pk=batch.owner_id)
        grouped = grouping.group_flights(owner)
        # New flight candidates join the trips detected around them (D-200).
        if grouped["candidates_created"]:
            from travel.history.tasks import queue_trip_detection

            span = FlightRecord.objects.filter(
                owner_id=batch.owner_id, import_batch_id=batch.pk, date__isnull=False
            ).aggregate(lo=Min("date"), hi=Max("date"))
            if span["lo"] is not None:
                queue_trip_detection(batch.owner_id, span["lo"], span["hi"])
    summary = {
        **summarize(rows),
        "records": {
            "new": counts["new"],
            "changed": counts["changed"],
            "identical": counts["identical"],
        },
        "grouping": {**grouped, "trips_flagged": flagged, "not_your_trip": not_yours},
        "imported_at": timezone.now().isoformat(),
    }
    if skipped is not None:
        # Rows that are not flights taken (a cancelled flight): listed, never imported.
        summary["skipped"] = len(skipped)
        summary["skipped_rows"] = [row.as_dict() for row in skipped[:REPORT_ROWS]]
    return summary


@importers.register(ImportBatch.Kind.FLIGHTS_TEMPLATE)
def import_flight_template(batch: ImportBatch) -> dict:
    assert batch.raw_file is not None  # importers run once the upload is archived
    with rawstore.open_original(batch.raw_file) as stream:
        handle = io.TextIOWrapper(stream, encoding="utf-8-sig", newline="")
        rows = read_template(handle)
    return import_rows(batch, rows)


def import_flight_export(batch: ImportBatch) -> dict:
    """MyFlightRadar24 and Flighty exports (formats.py): the same path after the mapping."""
    assert batch.raw_file is not None  # importers run once the upload is archived
    with rawstore.open_original(batch.raw_file) as stream:
        handle = io.TextIOWrapper(stream, encoding="utf-8-sig", newline="")
        parsed = formats.read(batch.kind, handle)
    summary = import_rows(batch, parsed.rows, parsed.skipped)
    summary["format"] = parsed.kind
    return summary


for _kind in formats.READERS:
    importers.register(_kind)(import_flight_export)
