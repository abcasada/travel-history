"""MyFlightRadar24 and Flighty importers (travel/flights/formats.py; D-380): each export is
mapped onto the template's row shape and then takes the template importer's path, so the tests
cover the mapping per format, the resolver hits and misses, the shared import (records, report,
grouping), idempotent re-imports and rule 7 for a confirmed trip. Fixtures are synthetic."""

import csv
import io

import pytest
from django.core.management import call_command

from tests.factories import UserFactory
from tests.flight_data import FIXTURES, load_reference
from tests.helpers import as_owner
from travel.core.rls import rls_context
from travel.flights import formats
from travel.flights.models import FlightLink, FlightRecord
from travel.history import importers, rawstore
from travel.history.models import ImportBatch
from travel.trips import candidates
from travel.trips.models import Leg, ReviewFlag, Trip

pytestmark = pytest.mark.django_db

MFR24 = FIXTURES / "mfr24_synthetic.csv"
FLIGHTY = FIXTURES / "flighty_synthetic.csv"


def parse(kind, path=None):
    path = path or (MFR24 if kind == formats.MFR24 else FLIGHTY)
    return formats.read(kind, io.StringIO(path.read_text(encoding="utf-8")))


def by_row(parsed):
    return {row.row_number: row for row in parsed.rows}


def problems(row):
    return {(p.field, p.reason) for p in row.problems}


def warnings(row):
    return {w.field for w in row.warnings}


def ident(airport):
    return airport.ident if airport else None


# --- Header detection and file errors (no database) -----------------------------------------


def test_header_detection_picks_the_format():
    mfr24 = next(csv.reader(MFR24.open()))
    flighty = next(csv.reader(FLIGHTY.open()))
    assert formats.detect_kind(mfr24) == formats.MFR24
    assert formats.detect_kind(flighty) == formats.FLIGHTY
    template = "trip_key,date,dep_time,from,to,cabin_class".split(",")
    assert formats.detect_kind(template) == formats.TEMPLATE
    assert formats.detect_kind(["Date", "Origin", "Destination"]) is None
    assert formats.detect_kind([]) is None
    # Case and punctuation don't matter.
    assert formats.detect_kind(["DATE", "From", "To", "Flight Class"]) == formats.MFR24
    assert formats.detect_kind(["From", "To", "Take-off (Actual)"]) == formats.FLIGHTY


def test_a_file_of_the_wrong_format_is_refused_with_a_hint():
    with pytest.raises(formats.FormatError, match="looks like a Flighty file"):
        formats.read(formats.MFR24, io.StringIO(FLIGHTY.read_text()))
    with pytest.raises(formats.FormatError, match="not a Flighty export: missing column"):
        formats.read(formats.FLIGHTY, io.StringIO("Date,Origin,Destination\n2020-01-01,A,B\n"))
    with pytest.raises(formats.FormatError, match="empty"):
        formats.read(formats.FLIGHTY, io.StringIO(""))


def test_airport_cells_try_iata_then_icao():
    assert formats.codes_in("Denver International Airport (DEN/KDEN)") == ["DEN", "KDEN"]
    assert formats.codes_in("Oslo Airport (/ENGM)") == ["ENGM"]
    assert formats.codes_in("Somewhere (ABC/)") == ["ABC"]
    assert formats.codes_in("Denver (DEN)") == ["DEN"]
    assert formats.codes_in("DEN") == ["DEN"]
    assert formats.codes_in("") == []
    assert formats._airline_codes("United Airlines (UA/UAL)") == ["UAL", "UA", "United Airlines"]


# --- MyFlightRadar24 ------------------------------------------------------------------------


@pytest.fixture
def reference(db):
    load_reference()


def test_mfr24_rows_map_to_the_template_shape(reference):
    parsed = parse(formats.MFR24)
    rows = by_row(parsed)
    assert len(rows) == 13 and parsed.skipped == []
    first = rows[2]
    assert not first.problems and not first.warnings
    assert first.values["date"] == "2019-06-14"
    assert (first.values["dep_time"], first.values["arr_time"]) == ("07:05", "08:10")
    assert (ident(first.fields["origin_airport"]), ident(first.fields["destination_airport"])) == (
        "KMCI",
        "KDEN",
    )
    assert first.fields["airline"].name == "United Airlines"
    assert first.fields["flight_number"] == "UA1234"
    assert first.fields["aircraft_type"].icao == "B738"
    assert first.values["registration"] == "N12345" and first.values["seat"] == "12A"
    # 1 window, 1 economy, 1 leisure; the second row's 3 aisle, 2 business, 2 business.
    assert (first.values["seat_type"], first.values["cabin_class"], first.values["purpose"]) == (
        "window",
        "economy",
        "Leisure",
    )
    second = rows[3]
    assert (second.values["seat_type"], second.values["cabin_class"], second.values["purpose"]) == (
        "aisle",
        "business",
        "Business",
    )
    assert "SYNTHETIC" in first.values["notes"]


def test_mfr24_unknown_times_partial_dates_and_year_only(reference):
    rows = by_row(parse(formats.MFR24))
    unknown = rows[4]  # 00:00:00 means "not known"
    assert unknown.values["dep_time"] == "" and unknown.values["arr_time"] == ""
    assert unknown.fields["dep_time"] is None and unknown.fields["arr_date"] is None
    month, year = rows[5], rows[6]
    assert (month.fields["date_precision"], month.values["date"]) == ("month", "2012-08")
    assert (year.fields["date_precision"], year.values["date"]) == ("year", "2005")
    assert year.values["flight_number"] == "" and not year.problems


def test_mfr24_misses_are_reported_and_alternatives_rescue_codes(reference):
    rows = by_row(parse(formats.MFR24))
    assert problems(rows[9]) == {("from", "unknown_airport")}  # ZZZ/ZZZZ: neither resolves
    assert rows[9].values["from"] == "ZZZ"  # the first reading is the one reported
    rescued = rows[10]  # XXX/EDDM: the IATA reading fails, the ICAO one resolves
    assert not rescued.problems
    assert ident(rescued.fields["origin_airport"]) == "EDDM"
    assert ident(rescued.fields["destination_airport"]) == "ENGM"  # "(/ENGM)": ICAO only
    assert problems(rows[13]) == {("airline", "unknown_airline")}
    assert rows[13].values["airline"] == "Fictional Air (FX/FXA)"  # the original, not a code
    assert {"aircraft", "cabin_class"} <= warnings(rows[13])  # unmatched type, private class
    assert rows[13].values["seat_type"] == "" and rows[13].values["purpose"] == ""


def test_mfr24_codeshare_history_and_bad_time(reference):
    rows = by_row(parse(formats.MFR24))
    codeshare = rows[8]  # AA6789 sold on a United flight
    assert not codeshare.problems and "flight_number" in warnings(codeshare)
    assert codeshare.fields["airline"].icao == "UAL"
    # Denver in 1994 is Stapleton: the IATA reading goes through the date overrides.
    assert ident(rows[11].fields["origin_airport"]) == "US-12484"
    assert rows[11].fields["airline"].icao == "TWA"
    bad = rows[14]
    assert bad.values["dep_time"] == "" and {"dep_time", "arr_time"} <= warnings(bad)
    overnight = rows[12]
    assert (overnight.values["dep_time"], overnight.values["arr_time"]) == ("22:30", "16:15")


def test_mfr24_header_variants_and_extra_columns_are_tolerated(reference):
    text = (
        "FLIGHT NUMBER,Date,From,To,Flight Class,Something New\n"
        "UA 1234,2019-06-14,MCI,DEN,2,whatever\n"
    )
    row = formats.read(formats.MFR24, io.StringIO(text)).rows[0]
    assert not row.problems and row.values["cabin_class"] == "business"
    assert row.fields["flight_number"] == "UA1234"


# --- Flighty --------------------------------------------------------------------------------


def test_flighty_actual_times_beat_scheduled_and_fall_back(reference):
    parsed = parse(formats.FLIGHTY)
    rows = by_row(parsed)
    assert len(rows) == 10
    actual = rows[2]  # gate times: actual departure 07:12 and arrival 08:24, not the schedule
    assert (actual.values["dep_time"], actual.values["arr_time"]) == ("07:12", "08:24")
    assert actual.fields["airline"].icao == "UAL" and actual.values["flight_number"] == "UA1234"
    assert actual.fields["aircraft_type"].icao == "B738"
    assert (actual.values["seat"], actual.values["seat_type"]) == ("12A", "window")
    assert (actual.values["cabin_class"], actual.values["purpose"]) == ("economy", "Leisure")
    assert actual.values["registration"] == "N12345"
    assert "PNR" not in str(actual.values) and "SYN123" not in str(actual.values)  # not kept
    scheduled = rows[3]  # only scheduled times, and take-off instead of gate departure
    assert (scheduled.values["dep_time"], scheduled.values["arr_time"]) == ("16:00", "19:25")
    assert scheduled.values["cabin_class"] == "premium_economy"
    iata = rows[4]  # airline given as "DL"; the bare flight number gets its code
    assert iata.fields["airline"].icao == "DAL" and iata.values["flight_number"] == "DL100"
    nothing = rows[7]
    assert nothing.values["dep_time"] == "" and nothing.values["arr_time"] == ""
    assert not nothing.problems and nothing.fields["airline"].icao == "AAL"


def test_flighty_cancelled_rows_are_skipped_and_reported(reference):
    parsed = parse(formats.FLIGHTY)
    assert [s.as_dict() for s in parsed.skipped] == [
        {"row": 5, "date": "2022-04-11", "from": "MCI", "to": "ORD", "reason": "cancelled"}
    ]
    assert 5 not in by_row(parsed)


def test_flighty_diverted_flight_lands_where_it_landed(reference):
    row = by_row(parse(formats.FLIGHTY))[6]
    assert row.values["to"] == "STL" and ident(row.fields["destination_airport"]) == "KSTL"
    assert "Diverted from MCI" in row.values["notes"] and "to" in warnings(row)
    assert (row.values["dep_time"], row.values["arr_time"]) == ("18:10", "20:45")


def test_flighty_overnight_misses_utc_and_codeshare(reference):
    rows = by_row(parse(formats.FLIGHTY))
    overnight = rows[8]
    assert overnight.values["arr_date"] == "2022-08-02" and overnight.values["arr_time"] == "15:58"
    assert overnight.values["cabin_class"] == "first"
    assert problems(rows[9]) == {("from", "unknown_airport")}
    assert problems(rows[12]) == {("airline", "unknown_airline")}
    utc = rows[11]  # "...T14:00Z" can't be shown as a local time
    assert utc.values["dep_time"] == "" and not utc.problems
    assert {"gate_departure_scheduled", "gate_arrival_scheduled"} <= warnings(utc)
    assert utc.values["purpose"] == ""  # "Other" is no purpose
    codeshare = rows[10]  # no Date cell: the date comes from the departure time
    assert codeshare.values["date"] == "2021-05-02" and "flight_number" in warnings(codeshare)


# --- Import through the worker path ---------------------------------------------------------


@pytest.fixture
def alice(reference):
    with as_owner():
        return UserFactory()


@pytest.fixture
def bob(reference):
    with as_owner():
        return UserFactory()


@pytest.fixture(autouse=True)
def bulk(settings, tmp_path):
    settings.BULK_DIR = tmp_path / "bulk"


def run(user, text, kind, tmp_path, name="export.csv") -> ImportBatch:
    path = tmp_path / f"t-{abs(hash(text))}.csv"
    path.write_text(text, encoding="utf-8")
    with rls_context(user.pk):
        raw = rawstore.find_existing(user.pk, rawstore.sha256_file(path))
        raw = raw or rawstore.store_file(user.pk, path, original_name=name)
        batch = ImportBatch.objects.create(owner=user, kind=kind, raw_file=raw)
    return importers.run(batch.pk, user.pk)


def records(user):
    with rls_context(user.pk):
        return list(FlightRecord.objects.order_by("row_number"))


def test_mfr24_import_counts_and_records(alice, bob, tmp_path):
    batch = run(alice, MFR24.read_text(), formats.MFR24, tmp_path)
    assert batch.status == ImportBatch.Status.DONE
    s = batch.summary
    assert s["format"] == formats.MFR24
    assert (s["rows"], s["resolved"], s["unmatched"]) == (13, 11, 2)
    assert s["records"] == {"new": 13, "changed": 0, "identical": 0}
    assert s["skipped"] == 0 and s["problems_by_reason"] == {
        "unknown_airport": 1,
        "unknown_airline": 1,
    }
    assert {r["row"] for r in s["unmatched_rows"]} == {9, 13}
    mine = records(alice)
    assert len(mine) == 13 and all(r.owner_id == alice.pk for r in mine)
    twins = [r for r in mine if r.date_precision == "year"]
    assert len(twins) == 2  # identical rows stay two flights
    assert records(bob) == []  # RLS: nobody else sees them
    assert s["grouping"]["legs_created"] >= 1  # flights became legs through the shared path


def test_flighty_import_counts_records_and_skipped_report(alice, tmp_path):
    batch = run(alice, FLIGHTY.read_text(), formats.FLIGHTY, tmp_path)
    s = batch.summary
    assert batch.status == ImportBatch.Status.DONE and s["format"] == formats.FLIGHTY
    assert (s["rows"], s["resolved"], s["unmatched"]) == (10, 8, 2)
    assert s["records"] == {"new": 10, "changed": 0, "identical": 0}
    assert s["skipped"] == 1 and s["skipped_rows"][0]["reason"] == "cancelled"
    assert len(records(alice)) == 10  # the cancelled flight is not a record
    diverted = next(r for r in records(alice) if r.to_code == "STL")
    assert diverted.destination_airport.ident == "KSTL"


def test_wrong_format_fails_the_batch_with_a_reason(alice, tmp_path):
    with pytest.raises(formats.FormatError, match="not a MyFlightRadar24 export"):
        run(alice, "Date,Origin,Destination\n2020-01-01,A,B\n", formats.MFR24, tmp_path)
    with rls_context(alice.pk):
        batch = ImportBatch.objects.get()
        assert batch.status == ImportBatch.Status.FAILED and "MyFlightRadar24" in batch.error
    assert records(alice) == []


@pytest.mark.parametrize("kind", [formats.MFR24, formats.FLIGHTY])
def test_reimport_is_idempotent(alice, tmp_path, kind):
    text = (MFR24 if kind == formats.MFR24 else FLIGHTY).read_text()
    first = run(alice, text, kind, tmp_path)
    again = run(alice, text, kind, tmp_path)
    assert again.summary["records"] == {"new": 0, "changed": 0, "identical": first.summary["rows"]}
    assert again.summary["grouping"]["legs_created"] == 0
    assert len(records(alice)) == first.summary["rows"]
    with rls_context(alice.pk):
        legs = Leg.objects.count()
    run(alice, text, kind, tmp_path)
    with rls_context(alice.pk):
        assert Leg.objects.count() == legs


def test_reimport_updates_changed_rows_keeps_absent_ones_and_ignores_time_edits(alice, tmp_path):
    text = MFR24.read_text()
    run(alice, text, formats.MFR24, tmp_path)
    # A seat edited, a departure time filled in (it isn't part of the identity), and the whole
    # second half of the file missing from the newer export: nothing is deleted (rule 6).
    lines = text.splitlines()
    newer = [lines[0], *lines[1:4]]
    newer[1] = newer[1].replace(",12A,", ",12B,")
    newer[3] = newer[3].replace(",00:00:00,00:00:00,", ",09:00:00,11:10:00,")
    again = run(alice, "\n".join(newer) + "\n", formats.MFR24, tmp_path)
    assert again.summary["records"] == {"new": 0, "changed": 2, "identical": 1}
    mine = records(alice)
    assert len(mine) == 13
    assert next(r for r in mine if r.row_number == 2).seat == "12B"
    filled = next(r for r in mine if r.row_number == 4)
    assert str(filled.dep_time) == "09:00:00"


def test_a_confirmed_trip_is_flagged_not_changed(alice, tmp_path):
    text = MFR24.read_text()
    run(alice, text, formats.MFR24, tmp_path)
    with rls_context(alice.pk):
        # MCI->DEN on 2019-06-14 and back on 06-20 grouped into one candidate; confirm it.
        trip = Trip.objects.get(status=Trip.Status.CANDIDATE, title="MCI → DEN → MCI")
        candidates.confirm(trip)
        before = list(
            Leg.objects.filter(trip=trip)
            .order_by("sequence")
            .values("pk", "notes", "flight_number")
        )
        assert len(before) == 2
    changed = text.replace(",12A,", ",12B,").replace("SYNTHETIC first leg", "SYNTHETIC edited")
    again = run(alice, changed, formats.MFR24, tmp_path)
    assert again.summary["records"]["changed"] == 1
    assert again.summary["grouping"]["trips_flagged"] == 1
    with rls_context(alice.pk):
        trip.refresh_from_db()
        assert trip.status == Trip.Status.CONFIRMED and trip.needs_review
        flag = ReviewFlag.objects.get(trip=trip)
        assert flag.reason == "source_changed"
        record = FlightRecord.objects.get(row_number=2)
        assert flag.details["flight_records"] == [record.pk]
        after = list(
            Leg.objects.filter(trip=trip)
            .order_by("sequence")
            .values("pk", "notes", "flight_number")
        )
        assert after == before  # the legs are exactly as they were
        assert FlightLink.objects.filter(record=record, leg__trip=trip).exists()


def test_command_line_import_detects_the_format(alice):
    with as_owner():
        call_command("flights_import", alice.email, str(FLIGHTY))
    with rls_context(alice.pk):
        batch = ImportBatch.objects.get()
        assert batch.kind == formats.FLIGHTY and batch.status == ImportBatch.Status.DONE


@pytest.mark.parametrize(
    ("kind", "path", "rows"),
    [(formats.MFR24, MFR24, 13), (formats.FLIGHTY, FLIGHTY, 10)],
)
def test_upload_api_takes_the_export_kinds_and_imports_them(client, alice, kind, path, rows):
    """No API change: the upload endpoint already lists these kinds; this is the same path the
    imports page uses (create, chunk, complete, then the worker job)."""
    import hashlib

    from travel.history import uploads

    with as_owner():
        client.force_login(alice)
    data = path.read_bytes()
    created = client.post(
        "/api/v1/uploads",
        {"filename": path.name, "size": len(data), "kind": kind},
        content_type="application/json",
    )
    assert created.status_code == 201
    upload_id = created.json()["id"]
    sent = client.put(
        f"/api/v1/uploads/{upload_id}/chunks/0",
        data,
        content_type="application/octet-stream",
        HTTP_X_CHUNK_SHA256=hashlib.sha256(data).hexdigest(),
    )
    assert sent.status_code == 200
    assert client.post(f"/api/v1/uploads/{upload_id}/complete").status_code == 202
    batch = uploads.process_upload(upload_id, alice.pk)
    assert batch.kind == kind and batch.status == ImportBatch.Status.DONE
    assert batch.summary["rows"] == rows and len(records(alice)) == rows
    # The same bytes again are recognised as a duplicate, not imported twice.
    again = client.post(
        "/api/v1/uploads",
        {"filename": path.name, "size": len(data), "kind": kind},
        content_type="application/json",
    ).json()["id"]
    client.put(
        f"/api/v1/uploads/{again}/chunks/0",
        data,
        content_type="application/octet-stream",
        HTTP_X_CHUNK_SHA256=hashlib.sha256(data).hexdigest(),
    )
    client.post(f"/api/v1/uploads/{again}/complete")
    assert uploads.process_upload(again, alice.pk).status == ImportBatch.Status.DUPLICATE
    assert len(records(alice)) == rows
    # The imports list shows the batch with its summary to the owner only.
    listed = client.get("/api/v1/imports").json()
    assert {b["kind"] for b in listed} == {kind}
