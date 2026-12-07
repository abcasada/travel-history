"""Applying a re-imported trip sheet to a trip edited in the app (item 43g, trip-sheet.md
§28.14, D-280) on SYNTHETIC workbooks: the review recomputes the diff against the trip as it is
now; applying all, some or none of it goes through the importer's path; nothing is deleted
unless ticked (rule 6), saved routes are never recomputed (rule 5), a stale look or a newer
sheet is refused, and afterwards the same sheet is "identical" while a changed one comes back to
review (rule 7)."""

import pytest

from tests.factories import PersonFactory, RouteFactory, user_with_person
from tests.helpers import as_owner
from tests.test_trip_sheet_import import (
    changed_rows,
    commit,
    import_once,
    preview,
    seen,
    trip_rows,
    upload,
)
from tests.tripsheet_data import FIELDS, LEGS, STOPS, example, leg, load_places, workbook
from travel.accounts.models import AuditLog
from travel.core.rls import rls_context
from travel.trips import services
from travel.trips.models import ReviewFlag, Route, TripSheetLink, TripSheetRecord

pytestmark = pytest.mark.django_db
API = "/api/v1"


@pytest.fixture(autouse=True)
def setup(settings, tmp_path):
    settings.BULK_DIR = tmp_path / "bulk"
    settings.TRAVEL_UPLOAD_CHUNK_BYTES = 1024  # what upload_all sends
    settings.TRAVEL_UPLOAD_MAX_BYTES = 2_000_000
    settings.TRAVEL_USER_QUOTA_BYTES = 20_000_000
    load_places()


@pytest.fixture
def alice(client):
    with as_owner():
        user = user_with_person(display_name="Alice Synth")
        client.force_login(user)
    client.user = user
    return client


def flagged(client, rows=None, name="v2.xlsx"):
    """Import the example, edit the trip in the app, re-import a changed sheet: one flag."""
    trip = import_once(client)
    with rls_context(client.user.pk):
        services.update_trip(client.user, trip, {"title": "Renamed in the app"})
    batch_id = upload(client, workbook({"Loop": rows or changed_rows()}), name=name)
    result = commit(client, batch_id, seen=seen(preview(client, batch_id)))
    assert result["results"][0]["outcome"] == "review"
    with rls_context(client.user.pk):
        flag = ReviewFlag.objects.filter(trip=trip, resolved_at__isnull=True).latest("pk")
    return trip, flag


def look(client, flag_id, expect=200) -> dict:
    response = client.get(f"{API}/review/flags/{flag_id}/sheet")
    assert response.status_code == expect, response.content
    return response.json()


def apply(client, flag_id, expect=200, **body) -> dict:
    response = client.post(
        f"{API}/review/flags/{flag_id}/apply-sheet", body, content_type="application/json"
    )
    assert response.status_code == expect, response.content
    return response.json()


def everything(view: dict) -> dict:
    diff = view["diff"]
    rows = lambda part: [r["sheet_key"] for k in ("added", "changed") for r in diff[part][k]]  # noqa: E731
    return {
        "seen": view["trip_updated_at"],
        "trip_fields": [c["field"] for c in diff["trip"]],
        "people": diff["people_added"],
        "tags": diff["tags_added"],
        "stops": rows("stops"),
        "legs": rows("legs"),
    }


def test_review_shows_the_sheet_against_the_trip_now(alice):
    _, flag = flagged(alice)
    view = look(alice, flag.pk)
    assert view["state"] == "current" and not view["trip_changed"]
    assert view["tab"] == "Loop" and view["original_name"] == "v2.xlsx"
    diff = view["diff"]
    assert diff["trip"] == []  # blank Title: not given
    assert [s["name"] for s in diff["stops"]["added"]] == ["Twin Synth"]
    assert [s["sheet_key"] for s in diff["stops"]["changed"]] == ["label:springs"]
    assert [s["name"] for s in diff["stops"]["kept"]] == ["Old Town Synth"]
    assert diff["stops"]["kept"][0]["stop_id"]
    (new_leg,) = diff["legs"]["added"]
    assert view["leg_needs"] == {new_leg["sheet_key"]: ["label:lake"]}
    assert len(diff["legs"]["kept"]) == 1


def test_apply_everything(alice):
    trip, flag = flagged(alice)
    stops_before, legs_before = trip_rows(alice.user, trip)
    with as_owner():
        routes_before = list(Route.objects.order_by("pk").values_list("pk", "leg_id", "geom"))
    view = look(alice, flag.pk)
    out = apply(alice, flag.pk, **everything(view))
    assert out["flag"]["resolved_at"] and out["resolved_flag_ids"] == [flag.pk]
    assert out["applied"]["stops"] == sorted(everything(view)["stops"])
    assert out["declined"]["legs"] == []

    stops, legs = trip_rows(alice.user, trip)
    assert trip.title == "Renamed in the app"  # the sheet didn't give one
    assert not trip.needs_review
    assert len(stops) == 5 and {s.pk for s in stops_before} <= {s.pk for s in stops}  # rule 6
    assert next(s for s in stops if s.sheet_key == "label:springs").notes.endswith("changed")
    assert len(legs) == 4 and {g.pk for g in legs_before} <= {g.pk for g in legs}
    # The new leg (13 June) goes in by time before the kept one (14 June); order kept otherwise.
    assert [g.pk for g in legs if g.pk in {b.pk for b in legs_before}] == [
        b.pk for b in legs_before
    ]
    assert legs[2].sheet_key.startswith("leg|drive|label:springs|label:lake")
    with as_owner():  # rule 5: no route version recomputed or replaced
        after = list(
            Route.objects.filter(leg_id__in=[b.pk for b in legs_before])
            .order_by("pk")
            .values_list("pk", "leg_id", "geom")
        )
        assert after == [r for r in routes_before if r[1] in {b.pk for b in legs_before}]
        audit = AuditLog.objects.get(action="trip_sheet_apply")
    assert audit.actor_id == alice.user.pk and audit.object_id == str(trip.pk)
    assert audit.details["flag_id"] == flag.pk and audit.details["applied"]["legs"]
    with rls_context(alice.user.pk):
        link = TripSheetLink.objects.get(owner=alice.user)
        record = TripSheetRecord.objects.get(pk=flag.details["record_id"])
        flag.refresh_from_db()
    assert link.applied_hash == record.content_hash and link.last_record_id == record.pk
    assert flag.resolved_by_id == alice.user.pk and flag.details["applied"]["legs"]

    # The same sheet again: identical. A changed one: back to review, never a silent update.
    again = upload(alice, workbook({"Loop": changed_rows()}), name="v3.xlsx")
    assert preview(alice, again)["tabs"][0]["outcome"] == "identical"
    rows = changed_rows()
    rows[0][1] = "Retitled by the sheet"  # Title (row 1, column B)
    newer = upload(alice, workbook({"Loop": rows}), name="v4.xlsx")
    assert preview(alice, newer)["tabs"][0]["outcome"] == "review"


def test_apply_some(alice):
    trip, flag = flagged(alice)
    stops_before, legs_before = trip_rows(alice.user, trip)
    view = look(alice, flag.pk)
    out = apply(alice, flag.pk, seen=view["trip_updated_at"], stops=["label:springs"])
    assert out["declined"]["stops"] and out["declined"]["legs"]
    stops, legs = trip_rows(alice.user, trip)
    assert [s.pk for s in stops] == [s.pk for s in stops_before]  # no new stop
    assert next(s for s in stops if s.sheet_key == "label:springs").notes.endswith("changed")
    assert [g.pk for g in legs] == [g.pk for g in legs_before]
    assert not trip.needs_review
    # What was declined isn't asked again for the same sheet.
    again = upload(alice, workbook({"Loop": changed_rows()}), name="v3.xlsx")
    assert preview(alice, again)["tabs"][0]["outcome"] == "identical"


def test_keep_the_apps_version(alice):
    trip, flag = flagged(alice)
    stops_before, legs_before = trip_rows(alice.user, trip)
    view = look(alice, flag.pk)
    out = apply(alice, flag.pk, seen=view["trip_updated_at"])
    assert out["applied"]["stops"] == [] and out["flag"]["resolved_at"]
    stops, legs = trip_rows(alice.user, trip)
    assert [(s.pk, s.notes) for s in stops] == [(s.pk, s.notes) for s in stops_before]
    assert [g.pk for g in legs] == [g.pk for g in legs_before]
    again = upload(alice, workbook({"Loop": changed_rows()}), name="v3.xlsx")
    assert preview(alice, again)["tabs"][0]["outcome"] == "identical"


def test_a_leg_needs_its_new_stop(alice):
    trip, flag = flagged(alice)
    view = look(alice, flag.pk)
    (new_leg,) = view["leg_needs"]
    out = apply(alice, flag.pk, 422, seen=view["trip_updated_at"], legs=[new_leg])
    assert out["stops"] == ["label:lake"]
    out = apply(alice, flag.pk, seen=view["trip_updated_at"], legs=[new_leg], stops=["label:lake"])
    _, legs = trip_rows(alice.user, trip)
    assert len(legs) == 4


def test_unknown_picks_are_refused(alice):
    _, flag = flagged(alice)
    view = look(alice, flag.pk)
    out = apply(alice, flag.pk, 422, seen=view["trip_updated_at"], stops=["label:nowhere"])
    assert out["unknown"] == {"stops": ["label:nowhere"]}
    out = apply(alice, flag.pk, 422, seen=view["trip_updated_at"], remove_stops=[999999])
    assert out["unknown"] == {"remove_stops": [999999]}


def test_nothing_is_deleted_unless_ticked(alice):
    trip, flag = flagged(alice)
    view = look(alice, flag.pk)
    kept_stop = view["diff"]["stops"]["kept"][0]["stop_id"]
    kept_leg = view["diff"]["legs"]["kept"][0]["leg_id"]
    apply(
        alice,
        flag.pk,
        **everything(view),
        remove_stops=[kept_stop],
        remove_legs=[kept_leg],
    )
    stops, legs = trip_rows(alice.user, trip)
    assert kept_stop not in [s.pk for s in stops] and len(stops) == 4
    assert kept_leg not in [g.pk for g in legs] and len(legs) == 3


def test_a_stale_look_is_refused_and_rediffed(alice):
    trip, flag = flagged(alice)
    view = look(alice, flag.pk)
    with rls_context(alice.user.pk):
        stop = next(s for s in trip_rows(alice.user, trip)[0] if s.sheet_key == "label:springs")
        services.update_stop(alice.user, stop, {"notes": "SYNTHETIC note: changed"})
    out = apply(alice, flag.pk, 409, **everything(view))
    assert out["state"] == "trip_changed"
    fresh = look(alice, flag.pk)
    assert fresh["trip_changed"] and fresh["diff"]["stops"]["changed"] == []  # now the same
    apply(alice, flag.pk, **everything(fresh))


def test_a_newer_sheet_replaces_the_flag(alice):
    trip, first = flagged(alice)
    rows = changed_rows()
    rows[0][1] = "Retitled by the sheet"
    batch_id = upload(alice, workbook({"Loop": rows}), name="v3.xlsx")
    commit(alice, batch_id, seen=seen(preview(alice, batch_id)))
    with rls_context(alice.user.pk):
        second = ReviewFlag.objects.filter(trip=trip).latest("pk")
    assert second.pk != first.pk
    view = look(alice, first.pk)
    assert view["state"] == "newer_sheet" and view["newer_flag_id"] == second.pk
    assert view["diff"] is None
    out = apply(alice, first.pk, 409, seen=view["trip_updated_at"])
    assert out["state"] == "newer_sheet" and out["newer_flag_id"] == second.pk

    view = look(alice, second.pk)
    assert [c["field"] for c in view["diff"]["trip"]] == ["title"]
    out = apply(alice, second.pk, seen=view["trip_updated_at"], trip_fields=["title"])
    assert sorted(out["resolved_flag_ids"]) == sorted([first.pk, second.pk])
    with rls_context(alice.user.pk):
        trip.refresh_from_db()
        assert trip.title == "Retitled by the sheet" and not trip.needs_review
    assert look(alice, first.pk)["state"] == "resolved"


def test_reimporting_the_applied_version_makes_an_older_flag_stale(alice):
    _, flag = flagged(alice)
    batch_id = upload(alice, workbook({"Loop": example()}), name="v1-again.xlsx")
    assert preview(alice, batch_id)["tabs"][0]["outcome"] == "identical"
    commit(alice, batch_id, seen=seen(preview(alice, batch_id)))
    assert look(alice, flag.pk)["state"] == "newer_sheet"


def test_leg_people_show_in_the_diff(alice):
    trip, _ = flagged(alice)
    with as_owner():
        PersonFactory(created_by=alice.user, display_name="Pat Example")
    pat = leg("", "springs", 10, "drive", "2015-06-14 09:00", people="me; Pat Example")
    legs = [*LEGS[:2], pat]
    rows = example(fields={**FIELDS, "Title": ""}, stops=STOPS, legs=legs)
    batch_id = upload(alice, workbook({"Loop": rows}), name="v3.xlsx")
    commit(alice, batch_id, seen=seen(preview(alice, batch_id)))
    with rls_context(alice.user.pk):
        newest = ReviewFlag.objects.filter(trip=trip).latest("pk")
    view = look(alice, newest.pk)
    (changed,) = view["diff"]["legs"]["changed"]
    (people,) = [c for c in changed["changes"] if c["field"] == "people"]
    assert people["old"] == "Alice Synth" and people["new"] == "Alice Synth, Pat Example"


def test_route_versions_are_never_recomputed(alice):
    trip = import_once(alice)
    _, legs = trip_rows(alice.user, trip)
    with as_owner():
        route = RouteFactory(leg=legs[1], created_by=alice.user)  # a saved route: an app edit
        legs[1].current_route = route
        legs[1].save(update_fields=["current_route"])
        before = list(Route.objects.order_by("pk").values_list("pk", "leg_id", "version", "geom"))
    rows = example(
        fields={**FIELDS, "Title": ""},
        legs=[
            LEGS[0],
            leg("", 8, "springs", "drive", "2015-06-12 10:50", "2015-06-12 12:20",
                notes="SYNTHETIC leg note"),
            LEGS[2],
        ],
    )  # fmt: skip
    batch_id = upload(alice, workbook({"Loop": rows}), name="v2.xlsx")
    commit(alice, batch_id, seen=seen(preview(alice, batch_id)))
    with rls_context(alice.user.pk):
        flag = ReviewFlag.objects.get(trip=trip)
    view = look(alice, flag.pk)
    assert [r["sheet_key"] for r in view["diff"]["legs"]["changed"]] == [legs[1].sheet_key]
    apply(alice, flag.pk, **everything(view))
    with as_owner():
        after = list(Route.objects.order_by("pk").values_list("pk", "leg_id", "version", "geom"))
        legs[1].refresh_from_db()
    assert after == before
    assert legs[1].start_utc.minute == 50 and legs[1].current_route_id == route.pk


def test_only_sheet_flags_can_be_applied(alice):
    trip = import_once(alice)
    with as_owner():
        other = ReviewFlag.objects.create(trip=trip, reason="source_changed", details={"x": 1})
    look(alice, other.pk, 404)
    apply(alice, other.pk, 404, seen=None)
