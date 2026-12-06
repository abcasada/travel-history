"""Home-period endpoints (work-order item 15, home-history.md §10.1-§10.2, D-160): own periods
only, for people the caller manages; other members' family-shared periods read-only; Viewers
read shared ones and write nothing (permissions.md §6.3 "Home periods"). Checked through the API
for every actor and at the SQL level as `travel_app`.

SYNTHETIC: addresses and pins are made up; pins sit near a public city centre."""

import datetime as dt

import pytest
from django.contrib.gis.geos import Point
from django.db import DatabaseError, transaction

from tests.factories import WICHITA, user_with_person
from tests.helpers import as_owner
from travel.core.rls import rls_context
from travel.geo.models import GeoNamesPlace
from travel.history import coverage, tasks
from travel.history.models import CoverageReport, HomePeriod, LocationPoint

pytestmark = [pytest.mark.django_db]

ACTORS = ["alice", "bob", "admin", "carol", "victor"]
PIN = {"lon": WICHITA.x, "lat": WICHITA.y}


def login(client, user):
    with as_owner():
        client.force_login(user)


@pytest.fixture
def homes(family):
    """Alice: a private home and a shared one (conftest, given dates here so they don't
    overlap), plus a detected suggestion."""
    with as_owner():
        HomePeriod.objects.filter(pk=family.alice_home.pk).update(valid_to=dt.date(1999, 12, 31))
        HomePeriod.objects.filter(pk=family.alice_shared_home.pk).update(
            valid_from=dt.date(2000, 1, 1), valid_to=dt.date(2009, 12, 31)
        )
        family.alice_suggestion = HomePeriod.objects.create(
            person=family.alice.person,
            managed_by=family.alice,
            point=Point(WICHITA.x + 0.01, WICHITA.y, srid=4326),
            valid_from=dt.date(2020, 1, 1),
            valid_to=dt.date(2020, 12, 31),
            status="suggested",
            source="detected",
            evidence={"algorithm": "night-v1", "nights_here": 300},
        )
    return family


@pytest.fixture
def queued(monkeypatch):
    """Coverage refreshes and detection runs the endpoints queue (not run here)."""
    calls = []
    monkeypatch.setattr(
        tasks.refresh_coverage_range, "defer", lambda **kw: calls.append(("coverage", kw))
    )
    monkeypatch.setattr(
        tasks, "queue_home_detection", lambda uid: calls.append(("detect", uid)) or True
    )
    return calls


# --- Reading -------------------------------------------------------------------------------


@pytest.mark.parametrize("actor", ACTORS)
def test_list_shows_only_own_periods(client, homes, actor):
    login(client, getattr(homes, actor))
    response = client.get("/api/v1/home-periods")
    assert response.status_code == 200
    ids = {p["id"] for p in response.json()}
    if actor == "alice":
        assert ids == {homes.alice_home.pk, homes.alice_shared_home.pk, homes.alice_suggestion.pk}
        assert all(p["editable"] for p in response.json())
    else:
        assert ids == set()


@pytest.mark.parametrize("actor", ACTORS)
def test_shared_periods_are_listed_read_only_on_request(client, homes, actor):
    login(client, getattr(homes, actor))
    body = client.get("/api/v1/home-periods?include_shared=true").json()
    shared = [p for p in body if p["id"] == homes.alice_shared_home.pk]
    assert len(shared) == 1  # every family account, Viewers too
    assert shared[0]["editable"] is (actor == "alice")
    private = {homes.alice_home.pk, homes.alice_suggestion.pk}
    assert bool(private & {p["id"] for p in body}) is (actor == "alice")


@pytest.mark.parametrize("actor", ACTORS)
def test_suggestions_are_own_only(client, homes, actor):
    login(client, getattr(homes, actor))
    body = client.get("/api/v1/home-periods/suggestions").json()
    assert [p["id"] for p in body] == ([homes.alice_suggestion.pk] if actor == "alice" else [])
    if actor == "alice":
        assert body[0]["evidence"]["nights_here"] == 300


def test_anonymous_gets_nothing(client, homes):
    for url in ("/api/v1/home-periods", "/api/v1/home-periods/suggestions"):
        assert client.get(url).status_code == 401
    assert (
        client.post("/api/v1/home-periods", PIN, content_type="application/json").status_code == 401
    )


# --- Creating ------------------------------------------------------------------------------


@pytest.mark.parametrize("actor", ACTORS)
def test_create_for_own_person(client, homes, actor, queued):
    user = getattr(homes, actor)
    login(client, user)
    response = client.post(
        "/api/v1/home-periods",
        {**PIN, "valid_from": "2010-01-01", "valid_to": "2015-12-31", "label": "Flat"},
        content_type="application/json",
    )
    if actor == "victor":
        assert response.status_code == 403
        return
    assert response.status_code == 201, response.content
    body = response.json()
    assert (body["status"], body["source"], body["person_id"]) == (
        "confirmed",
        "manual",
        user.person_id,
    )
    # A confirmed home of the user's own person can move coverage zones.
    assert queued == [
        ("coverage", {"owner_id": user.pk, "first": "2010-01-01", "last": "2015-12-31"})
    ]


@pytest.mark.parametrize("actor", ACTORS)
def test_create_for_someone_else(client, homes, actor, queued):
    """Only for a person the caller manages: the Admin manages `kid`; nobody manages Bob's
    person but Bob."""
    login(client, getattr(homes, actor))
    for person, allowed in ((homes.kid, actor == "admin"), (homes.bob.person, actor == "bob")):
        response = client.post(
            "/api/v1/home-periods",
            {**PIN, "person_id": person.pk},
            content_type="application/json",
        )
        assert (response.status_code == 201) is allowed, (person, response.content)
        if not allowed:
            assert response.status_code == 403
    # A managed person's home doesn't move the caller's coverage.
    assert all(
        kind != "coverage" or kw["owner_id"] == getattr(homes, actor).pk for kind, kw in queued
    )


def test_create_needs_a_place_and_ordered_dates(client, homes):
    login(client, homes.bob)
    post = lambda body: client.post("/api/v1/home-periods", body, content_type="application/json")  # noqa: E731
    assert post({}).status_code == 422
    assert post({"lon": 1.0}).status_code == 422
    assert (
        post(
            {"address": "5 Synthetic St", "valid_from": "2020-02-02", "valid_to": "2020-01-01"}
        ).status_code
        == 422
    )
    assert post({"address": "5 Synthetic St"}).status_code == 201


# --- Changing ------------------------------------------------------------------------------


@pytest.mark.parametrize("actor", ACTORS)
def test_edit_and_delete_only_own(client, homes, actor, queued):
    login(client, getattr(homes, actor))
    for period in (homes.alice_home, homes.alice_shared_home):
        patch = client.patch(
            f"/api/v1/home-periods/{period.pk}", {"label": "x"}, content_type="application/json"
        )
        delete = client.delete(f"/api/v1/home-periods/{period.pk}")
        if actor == "alice":
            assert patch.status_code == 200
            assert delete.status_code == 204
            continue
        # A shared period is visible (403); a private one doesn't exist for them (404).
        expected = 403 if period.shared_with_family else 404
        assert (patch.status_code, delete.status_code) == (expected, expected)
    with as_owner():
        assert HomePeriod.objects.filter(pk=homes.alice_home.pk).exists() is (actor != "alice")


@pytest.mark.parametrize("actor", ACTORS)
def test_confirm_reject_only_own_suggestions(client, homes, actor, queued):
    login(client, getattr(homes, actor))
    url = f"/api/v1/home-periods/{homes.alice_suggestion.pk}"
    for status in ("confirmed", "rejected"):
        response = client.patch(url, {"status": status}, content_type="application/json")
        assert response.status_code == (200 if actor == "alice" else 404)
    with as_owner():
        assert HomePeriod.objects.get(pk=homes.alice_suggestion.pk).status == (
            "rejected" if actor == "alice" else "suggested"
        )


def test_confirming_editing_and_rejecting_a_suggestion(client, homes, queued):
    login(client, homes.alice)
    url = f"/api/v1/home-periods/{homes.alice_suggestion.pk}"
    # Rejecting takes no other change, and a manual period is deleted rather than rejected.
    assert (
        client.patch(
            url, {"status": "rejected", "label": "x"}, content_type="application/json"
        ).status_code
        == 422
    )
    manual = f"/api/v1/home-periods/{homes.alice_home.pk}"
    assert (
        client.patch(manual, {"status": "rejected"}, content_type="application/json").status_code
        == 422
    )
    # Editing a suggestion confirms it: the user's word from now on.
    body = client.patch(
        url, {"valid_to": "2021-03-01", "label": "Flat"}, content_type="application/json"
    ).json()
    assert (body["status"], body["valid_to"], body["label"]) == ("confirmed", "2021-03-01", "Flat")
    assert queued[-1] == (
        "coverage",
        {"owner_id": homes.alice.pk, "first": "2020-01-01", "last": "2021-03-01"},
    )
    # Rejected: only confirming brings it back.
    assert (
        client.patch(url, {"status": "rejected"}, content_type="application/json").status_code
        == 200
    )
    assert client.patch(url, {"label": "y"}, content_type="application/json").status_code == 409
    again = client.patch(url, {"status": "confirmed"}, content_type="application/json")
    assert again.json()["status"] == "confirmed"
    # Open-ended: valid_to null clears the end.
    assert (
        client.patch(url, {"valid_to": None}, content_type="application/json").json()["valid_to"]
        is None
    )


@pytest.mark.parametrize("actor", ACTORS)
def test_detection_on_request(client, homes, actor, queued):
    login(client, getattr(homes, actor))
    response = client.post("/api/v1/home-periods/detect")
    if actor == "victor":
        assert response.status_code == 403
        return
    assert response.status_code == 202
    assert queued == [("detect", getattr(homes, actor).pk)]


# --- Validation (§10.2) --------------------------------------------------------------------


def _create(client, **body):
    return client.post("/api/v1/home-periods", {**PIN, **body}, content_type="application/json")


def test_overlaps_are_refused_unless_both_allow_them(client, family, queued):
    login(client, family.bob)
    first = _create(client, valid_from="2010-01-01", valid_to="2014-12-31").json()
    clash = _create(client, valid_from="2014-06-01", valid_to="2016-12-31")
    assert clash.status_code == 409
    assert [c["id"] for c in clash.json()["conflicts"]] == [first["id"]]
    # Allowed on one side only: still refused.
    assert _create(client, valid_from="2014-06-01", overlap_allowed=True).status_code == 409
    client.patch(
        f"/api/v1/home-periods/{first['id']}",
        {"overlap_allowed": True},
        content_type="application/json",
    )
    college = _create(client, valid_from="2014-06-01", valid_to="2016-12-31", overlap_allowed=True)
    assert college.status_code == 201
    # A long stay lies inside a home by definition; two long stays can't overlap.
    assert (
        _create(
            client, kind="long_stay", valid_from="2012-03-01", valid_to="2012-05-01"
        ).status_code
        == 201
    )
    assert (
        _create(
            client, kind="long_stay", valid_from="2012-04-01", valid_to="2012-04-20"
        ).status_code
        == 409
    )
    # Open ends overlap everything after (or before) them.
    assert _create(client, valid_from="2020-01-01").status_code == 201
    assert _create(client, valid_from="2030-01-01", valid_to="2031-01-01").status_code == 409
    assert _create(client, valid_to="2009-12-31").status_code == 201
    assert _create(client, valid_to="2010-01-01").status_code == 409
    # Suggestions and rejected periods never conflict.
    with as_owner():
        HomePeriod.objects.create(
            person=family.bob.person,
            managed_by=family.bob,
            address="Suggested",
            valid_from=dt.date(2011, 1, 1),
            status="suggested",
            source="detected",
        )
    assert _create(client, valid_from="2018-01-01", valid_to="2019-12-31").status_code == 201


def test_validation_reports_gaps_overlaps_and_the_current_home(client, family, queued):
    login(client, family.bob)
    a = _create(client, valid_from="2000-01-01", valid_to="2004-12-31").json()["id"]
    b = _create(client, valid_from="2005-01-01", valid_to="2009-06-30").json()["id"]
    c = _create(client, valid_from="2010-01-01").json()["id"]  # still current
    _create(client, kind="long_stay", valid_from="2011-01-01", valid_to="2011-03-01")
    body = client.get("/api/v1/home-periods/validation").json()
    assert body["person_id"] == family.bob.person_id
    assert body["gaps"] == [
        {"after_id": b, "before_id": c, "start": "2009-07-01", "end": "2009-12-31", "days": 184}
    ]
    assert body["overlaps"] == [] and body["current_ids"] == [c]
    # An overlap that was allowed and is no longer (as the owner role, past the API's check).
    with as_owner():
        HomePeriod.objects.filter(pk__in=[a, b]).update(valid_to=dt.date(2005, 3, 1))
    body = client.get("/api/v1/home-periods/validation").json()
    assert body["overlaps"] == [
        {"first_id": a, "second_id": b, "start": "2005-01-01", "end": "2005-03-01"}
    ]
    # Only the caller's own rows: Alice sees nothing of Bob's.
    login(client, family.alice)
    other = client.get(f"/api/v1/home-periods/validation?person={family.bob.person_id}").json()
    assert other["gaps"] == [] and other["current_ids"] == []


# --- Row-level security as travel_app ----------------------------------------------------


def _sql_denied(fn) -> bool:
    try:
        with transaction.atomic():
            fn()
    except DatabaseError:
        return True
    return False


def test_rls_viewers_write_no_home_periods(family):
    with rls_context(family.victor.pk):
        assert _sql_denied(
            lambda: HomePeriod.objects.create(
                person=family.victor.person, managed_by=family.victor, address="V"
            )
        )
        assert HomePeriod.objects.filter(pk=family.alice_shared_home.pk).exists()
        assert not HomePeriod.objects.filter(pk=family.alice_home.pk).exists()


def test_rls_nobody_writes_someone_elses_period(family):
    for actor in (family.bob, family.admin, family.carol):
        with rls_context(actor.pk):
            assert HomePeriod.objects.filter(pk=family.alice_shared_home.pk).update(label="x") == 0
            assert HomePeriod.objects.filter(pk=family.alice_home.pk).delete()[0] == 0
            assert _sql_denied(
                lambda a=actor: HomePeriod.objects.create(
                    person=family.alice.person, managed_by=a, address="Hijack"
                )
            )
            assert _sql_denied(
                lambda: HomePeriod.objects.create(
                    person=family.alice.person, managed_by=family.alice, address="Forged"
                )
            )


# --- Coverage follows a newly confirmed home (D-140) ---------------------------------------


def test_a_newly_confirmed_home_changes_the_coverage_zone(client, queued):
    with as_owner():
        user = user_with_person()
        GeoNamesPlace.objects.create(
            geonameid=990101, name="Synthville", point=WICHITA, timezone="America/Chicago"
        )
        GeoNamesPlace.objects.create(
            geonameid=990102,
            name="Synthburg",
            point=Point(13.40, 52.52, srid=4326),
            timezone="Europe/Berlin",
        )
        LocationPoint.objects.bulk_create(
            LocationPoint(
                owner=user,
                ts=dt.datetime(2026, 5, d, 18, tzinfo=dt.UTC),
                geom=WICHITA,
                source="owntracks",
            )
            for d in (3, 4, 5)
        )
        suggestion = HomePeriod.objects.create(
            person=user.person,
            managed_by=user,
            point=Point(13.40, 52.52, srid=4326),
            valid_from=dt.date(2026, 5, 4),
            valid_to=dt.date(2026, 5, 4),
            status="suggested",
            source="detected",
        )
    day = dt.date(2026, 5, 4)
    with rls_context(user.pk):
        coverage.compute_days(user.pk, day, day)

    def zone():
        with rls_context(user.pk):
            row = CoverageReport.objects.get(owner=user, day=day, source="owntracks")
        return row.tz, row.tz_source

    assert zone() == ("America/Chicago", "points")  # a suggestion doesn't count
    login(client, user)
    response = client.patch(
        f"/api/v1/home-periods/{suggestion.pk}",
        {"status": "confirmed"},
        content_type="application/json",
    )
    assert response.status_code == 200
    ((kind, kwargs),) = queued
    assert kind == "coverage" and kwargs == {
        "owner_id": user.pk,
        "first": "2026-05-04",
        "last": "2026-05-04",
    }
    tasks.refresh_coverage_range(**kwargs)  # what the worker runs
    assert zone() == ("Europe/Berlin", "home")
