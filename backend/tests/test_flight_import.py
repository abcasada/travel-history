"""Flight template importer (ImportBatch kind flights_template): records land as the owner's
data under row-level security; re-imports skip identical rows, update changed ones and never
delete absent ones (CLAUDE.md rule 6); the command-line import runs as the runtime role."""

import datetime as dt
import shutil

import pytest
from django.core.management import call_command

from tests.factories import UserFactory
from tests.flight_data import SPREADSHEET, load_reference
from tests.helpers import as_owner
from travel.accounts.models import Role
from travel.core.rls import rls_context
from travel.flights import convert, grouping
from travel.flights.models import FlightRecord
from travel.history import importers, rawstore
from travel.history.models import ImportBatch
from travel.trips import services, transfers
from travel.trips.models import Leg, ReviewFlag, Trip

pytestmark = pytest.mark.django_db

HEADER = ",".join(convert.COLUMNS) + "\n"


@pytest.fixture(autouse=True)
def setup(settings, tmp_path):
    settings.BULK_DIR = tmp_path / "bulk"
    load_reference()


@pytest.fixture
def alice():
    with as_owner():
        return UserFactory()


@pytest.fixture
def bob():
    with as_owner():
        return UserFactory()


def run(user, text, tmp_path, name="flights.template.csv") -> ImportBatch:
    path = tmp_path / f"t-{hash(text)}.csv"
    path.write_text(text, encoding="utf-8")
    with rls_context(user.pk):
        raw = rawstore.find_existing(user.pk, rawstore.sha256_file(path))
        raw = raw or rawstore.store_file(user.pk, path, original_name=name)
        batch = ImportBatch.objects.create(owner=user, kind="flights_template", raw_file=raw)
    return importers.run(batch.pk, user.pk)


def records(user):
    with rls_context(user.pk):
        return list(FlightRecord.objects.order_by("row_number"))


def row(date="1998-03-14", origin="MCI", dest="DEN", airline="UA", number="1234", notes=""):
    values = dict.fromkeys(convert.COLUMNS, "")
    values.update(
        {
            "date": date,
            "from": origin,
            "to": dest,
            "airline": airline,
            "flight_number": number,
            "notes": notes,
        }
    )
    return ",".join(values[c] for c in convert.COLUMNS) + "\n"


def test_converted_spreadsheet_imports_as_owner(alice, bob, tmp_path):
    source = tmp_path / "flights.csv"
    shutil.copy(SPREADSHEET, source)
    _, paths, _ = convert.convert_file(source)
    batch = run(alice, paths["template"].read_text(encoding="utf-8"), tmp_path)
    assert batch.status == ImportBatch.Status.DONE
    assert batch.summary["rows"] == 15
    assert batch.summary["resolved"] == 8 and batch.summary["unmatched"] == 7
    assert batch.summary["records"] == {"new": 15, "changed": 0, "identical": 0}
    # Row numbers of the template file (header is row 1; the blank source row is gone).
    assert {r["row"] for r in batch.summary["unmatched_rows"]} == {6, 7, 9, 11, 12, 13, 16}
    mine = records(alice)
    assert len(mine) == 15 and all(r.owner_id == alice.pk for r in mine)
    first = mine[0]
    assert first.origin_airport.ident == "KMCI" and first.destination_airport.ident == "KDEN"
    assert first.airline.name == "United Airlines" and first.aircraft_type.icao == "B733"
    assert first.participants == ["Pat Example", "Sam Example"]
    stapleton = next(r for r in mine if r.date_precision == "month")
    assert stapleton.destination_airport.ident == "US-12484"
    unmatched = [r for r in mine if r.status == FlightRecord.Status.UNMATCHED]
    assert {p["reason"] for r in unmatched for p in r.problems} >= {
        "ambiguous_airport",
        "airport_closed",
        "bad_date",
        "unknown_airport",
        "ambiguous_airline",
    }
    twins = [r for r in mine if r.date_precision == "year" and r.from_code == "MCI"]
    assert len(twins) == 2  # identical rows stay two flights
    assert records(bob) == []  # RLS: nobody else sees them


def test_reimport_skips_identical_updates_changed_keeps_absent(alice, tmp_path):
    first = run(alice, HEADER + row() + row("1999-01-01", number="9"), tmp_path)
    assert first.summary["records"] == {"new": 2, "changed": 0, "identical": 0}
    second = run(alice, HEADER + row(notes="window seat") + row("2001-01-01"), tmp_path)
    assert second.summary["records"] == {"new": 1, "changed": 1, "identical": 0}
    mine = records(alice)
    assert len(mine) == 3  # the 1999 flight is absent from the second file and stays
    assert next(r for r in mine if r.date.year == 1998).notes == "window seat"
    third = run(alice, HEADER + row(notes="window seat") + row("2001-01-01") + "\n", tmp_path)
    assert third.summary["records"] == {"new": 0, "changed": 0, "identical": 2}


def test_rejects_files_that_are_not_templates(alice, tmp_path):
    with pytest.raises(Exception, match="not a flight template"):
        run(alice, "Date Flown,From,To\n1998-01-01,MCI,DEN\n", tmp_path)
    with rls_context(alice.pk):
        batch = ImportBatch.objects.get(owner=alice)
    assert batch.status == ImportBatch.Status.FAILED and "flights_convert" in batch.error


def test_command_imports_as_the_user_under_rls(alice, tmp_path, capsys):
    path = tmp_path / "flights.template.csv"
    path.write_text(HEADER + row(), encoding="utf-8")
    with as_owner():
        call_command("flights_import", alice.email, str(path))
        call_command("flights_import", alice.email, str(path))  # same file again
    out = capsys.readouterr().out
    assert "1 resolved, 0 unmatched" in out and "duplicate" in out
    with rls_context(alice.pk):
        batches = list(ImportBatch.objects.filter(owner=alice).order_by("pk"))
        raw = batches[0].raw_file
    assert [b.status for b in batches] == ["done", "duplicate"]
    assert raw.uploaded_via == "api" and raw.original_name == "flights.template.csv"
    assert len(records(alice)) == 1


def test_command_refuses_viewers(tmp_path):
    from django.core.management.base import CommandError

    with as_owner():
        viewer = UserFactory(role=Role.VIEWER)
    path = tmp_path / "flights.template.csv"
    path.write_text(HEADER + row(), encoding="utf-8")
    with as_owner(), pytest.raises(CommandError):
        call_command("flights_import", viewer.email, str(path))


# --- Re-import after a transfer or a join (delta review D-2, D-400) ----------------------------


def _trip_of(user, year):
    """The trip holding the user's flight leg of that year (read as the owner role)."""
    with as_owner():
        from travel.flights.models import FlightLink

        link = FlightLink.objects.get(owner=user, record__date__year=year)
        return Trip.objects.get(pk=link.leg.trip_id)


def _two_confirmed_trips(alice, tmp_path):
    run(alice, HEADER + row() + row("1999-01-01", number="9"), tmp_path)
    mine, moved = _trip_of(alice, 1999), _trip_of(alice, 1998)
    assert mine.pk != moved.pk
    with as_owner():
        Trip.objects.filter(pk__in=[mine.pk, moved.pk]).update(status=Trip.Status.CONFIRMED)
    return mine, moved


def _flags(trip):
    with as_owner():
        return list(ReviewFlag.objects.filter(trip=trip))


def _reimport_changed(alice, tmp_path):
    """Both flights changed: the 1998 one is on a trip Alice no longer owns."""
    return run(
        alice, HEADER + row(notes="aisle") + row("1999-01-01", number="9", notes="aisle"), tmp_path
    )


def test_reimport_after_a_transfer_flags_only_the_importers_trips(alice, bob, tmp_path):
    mine, moved = _two_confirmed_trips(alice, tmp_path)
    with rls_context(alice.pk):
        _, offers = transfers.offer(alice, transfers.OfferRequest(bob.pk, [moved.pk], []))
    with rls_context(bob.pk):
        transfers.accept(bob, [o.pk for o in offers])
    with as_owner():
        # Alice still sees the trip (family visibility): the flag insert used to be refused.
        Trip.objects.filter(pk=moved.pk).update(visibility="family")
    batch = _reimport_changed(alice, tmp_path)
    assert batch.status == ImportBatch.Status.DONE
    assert batch.summary["records"]["changed"] == 2
    assert batch.summary["grouping"]["trips_flagged"] == 1
    assert batch.summary["grouping"]["not_your_trip"] == 1
    assert [f.details["flight_records"] for f in _flags(mine)] == [
        [r.pk for r in records(alice) if r.date.year == 1999]
    ]
    assert _flags(moved) == []  # never touch another owner's trip
    with as_owner():
        assert not Trip.objects.get(pk=moved.pk).needs_review


def test_reimport_after_a_transfer_out_of_sight(alice, bob, tmp_path):
    mine, moved = _two_confirmed_trips(alice, tmp_path)
    with rls_context(alice.pk):
        _, offers = transfers.offer(alice, transfers.OfferRequest(bob.pk, [moved.pk], []))
    with rls_context(bob.pk):
        transfers.accept(bob, [o.pk for o in offers])
    batch = _reimport_changed(alice, tmp_path)
    assert batch.status == ImportBatch.Status.DONE
    assert batch.summary["grouping"]["trips_flagged"] == 1
    assert len(_flags(mine)) == 1 and _flags(moved) == []


def test_reimport_after_a_join_flags_only_the_importers_trips(alice, bob, tmp_path):
    mine, joined = _two_confirmed_trips(alice, tmp_path)
    with rls_context(bob.pk):
        bobs = services.create_trip(
            bob,
            {"title": "Bob's", "start_date": dt.date(1998, 3, 1), "end_date": dt.date(1998, 3, 30)},
        )
    with as_owner():
        # What `app.join_trip` leaves: Alice's legs become her contributions on Bob's trip.
        Leg.objects.filter(trip=joined).update(
            trip=bobs, is_contribution=True, author=alice, participant_scope="author"
        )
        Trip.objects.filter(pk=bobs.pk).update(visibility="family")
        Trip.objects.filter(pk=joined.pk).delete()
    batch = _reimport_changed(alice, tmp_path)
    assert batch.status == ImportBatch.Status.DONE
    assert batch.summary["grouping"]["trips_flagged"] == 1
    assert batch.summary["grouping"]["not_your_trip"] == 1
    assert len(_flags(mine)) == 1 and _flags(bobs) == []


def test_records_and_their_flags_commit_together(alice, tmp_path, monkeypatch):
    run(alice, HEADER + row(), tmp_path)

    def broken(*args, **kwargs):
        raise RuntimeError("flagging failed")

    monkeypatch.setattr(grouping, "flag_changed", broken)
    with pytest.raises(RuntimeError):
        run(alice, HEADER + row(notes="aisle"), tmp_path)
    # Nothing was stored, so a retry still sees the change and raises the flags (rule 7).
    assert [r.notes for r in records(alice)] == [""]
    monkeypatch.undo()
    retry = run(alice, HEADER + row(notes="aisle"), tmp_path)
    assert retry.summary["records"]["changed"] == 1
