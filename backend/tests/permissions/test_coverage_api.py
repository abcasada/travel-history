"""Daily coverage and the bake-off page (work-order item 12, tracking.md §9.3, D-140): own only,
never the Admin, never another member (PLAN.md §6.3 "Daily coverage"). Checked at the API level
for every actor and at the SQL level as `travel_app` under each RLS context. Alice and Bob have
coverage for the same day and source, so a missing owner check would show up as extra rows."""

import datetime as dt

import pytest
from django.db import DatabaseError, connection, transaction

from tests.factories import WICHITA
from tests.helpers import as_owner
from travel.core.rls import rls_context
from travel.history import coverage
from travel.history.models import CoverageReport, LocationPoint

pytestmark = [pytest.mark.django_db]

DAY = dt.date(2026, 5, 4)
ACTORS = ["alice", "bob", "admin", "carol", "victor"]
# Points per actor on DAY (owntracks): Alice 3, Bob 2, everyone else none.
POINTS = {"alice": 3, "bob": 2}


@pytest.fixture
def history(family):
    with as_owner():
        for user, n in ((family.alice, 3), (family.bob, 2)):
            LocationPoint.objects.bulk_create(
                LocationPoint(
                    owner=user,
                    ts=dt.datetime.combine(DAY, dt.time(10 + i), tzinfo=dt.UTC),
                    geom=WICHITA,
                    source="owntracks",
                )
                for i in range(n)
            )
    for user in (family.alice, family.bob):
        with rls_context(user.pk):
            coverage.compute_days(user.pk, DAY, DAY)
    return family


def login(client, user):
    with as_owner():
        client.force_login(user)


URL = f"/api/v1/history/bakeoff?from={DAY - dt.timedelta(days=3)}&to={DAY + dt.timedelta(days=3)}"


@pytest.mark.parametrize("actor", ACTORS)
def test_api_bakeoff_shows_only_own_coverage(client, history, actor):
    login(client, getattr(history, actor))
    response = client.get(URL)
    assert response.status_code == 200
    body = response.json()
    points = sum(
        s["points"] for d in body["days"] for s in d["sources"] if s["source"] == "owntracks"
    )
    assert points == POINTS.get(actor, 0)
    assert body["summary"]["days_compared"] == (1 if actor in POINTS else 0)
    # Alice and Bob track but have no confirmed home; nobody else tracks (D-250).
    expected = "no_home_reference" if actor in POINTS else "no_tracking"
    assert body["summary"]["trip_comparison"] == expected


@pytest.mark.parametrize("actor", [*ACTORS, "anon"])
def test_api_trip_comparison_reads_only_own_history(client, history, actor):
    if actor != "anon":
        login(client, getattr(history, actor))
    response = client.get(URL.replace("/bakeoff?", "/bakeoff/trips?"))
    if actor == "anon":
        assert response.status_code == 401
        return
    assert response.status_code == 200
    body = response.json()
    # Only Alice and Bob have self-hosted points (and no confirmed home, or no Google history):
    # everyone else sees none of theirs.
    if actor in POINTS:
        assert body["status"] in ("no_google", "no_home_reference")
    else:
        assert body["status"] == "no_tracking"
    assert body["rows"] == [] and body["boundary_minutes"] == 30
    assert body["no_trip_missed"] is False


def test_api_trip_comparison_range_is_checked(client, history):
    login(client, history.alice)
    response = client.get("/api/v1/history/bakeoff/trips?from=2026-01-01&to=2027-06-01")
    assert response.status_code == 422


@pytest.mark.parametrize("actor", ACTORS)
def test_api_bakeoff_day_is_own_only(client, history, actor):
    login(client, getattr(history, actor))
    response = client.get(f"/api/v1/history/bakeoff/days/{DAY}")
    if actor not in POINTS:
        assert response.status_code == 404
        return
    assert response.status_code == 200
    own = {s["source"]: s["empty_hours"] for s in response.json()["sources"]}
    assert len(own["owntracks"]) == 24 - POINTS[actor]
    assert own["owntracks"][0]["start"].startswith(f"{DAY}T00:00:00")


@pytest.mark.parametrize("actor", ACTORS)
def test_api_refresh_recomputes_only_the_callers_rows(client, history, actor):
    with as_owner():
        before = {(r.owner_id, r.source): r.computed_at for r in CoverageReport.objects.all()}
    login(client, getattr(history, actor))
    response = client.post(
        "/api/v1/history/bakeoff/refresh",
        {"from": str(DAY), "to": str(DAY)},
        content_type="application/json",
    )
    assert response.status_code == 200
    assert response.json()["days"] == (1 if actor in POINTS else 0)
    with as_owner():
        after = {(r.owner_id, r.source): r.computed_at for r in CoverageReport.objects.all()}
    assert after.keys() == before.keys()
    me = getattr(history, actor).pk
    changed = {key[0] for key in before if after[key] != before[key]}
    assert changed <= {me}


@pytest.mark.parametrize("actor", ["anon", "ivan"])
@pytest.mark.parametrize("path", [URL, f"/api/v1/history/bakeoff/days/{DAY}"])
def test_api_refuses_signed_out_and_deactivated(client, history, actor, path):
    if actor != "anon":
        login(client, getattr(history, actor))
    assert client.get(path).status_code == 401


def test_api_rejects_long_or_reversed_ranges(client, history):
    login(client, history.alice)
    assert client.get("/api/v1/history/bakeoff?from=2024-01-01&to=2026-01-01").status_code == 422
    assert client.get("/api/v1/history/bakeoff?from=2026-01-02&to=2026-01-01").status_code == 422


# --- SQL level, as travel_app ----------------------------------------------------------------


@pytest.mark.parametrize("actor", [*ACTORS, "ivan", None])
def test_rls_coverage_rows_are_own_only(history, actor):
    user_id = getattr(history, actor).pk if actor else None
    with rls_context(user_id):
        owners = set(CoverageReport.objects.values_list("owner_id", flat=True))
    assert owners == ({user_id} if actor in POINTS else set())


def test_rls_another_users_coverage_cannot_be_written(history):
    bob = history.bob.pk
    with rls_context(history.alice.pk), connection.cursor() as cursor:
        with pytest.raises(DatabaseError, match="row-level security"), transaction.atomic():
            cursor.execute(
                "INSERT INTO history_coveragereport (owner_id, day, source, tz, tz_source,"
                " day_start, hours_in_day, points, hours_with_points, hours_covered,"
                " empty_hours, longest_gap_s, computed_at)"
                " VALUES (%s, '2026-01-01', 'owntracks', 'UTC', 'utc', now(), 24, 1, 1, 1,"
                " '{}', 0, now())",
                [bob],
            )
        cursor.execute("UPDATE history_coveragereport SET points = 99 WHERE owner_id = %s", [bob])
        assert cursor.rowcount == 0
        cursor.execute("DELETE FROM history_coveragereport WHERE owner_id = %s", [bob])
        assert cursor.rowcount == 0
    with as_owner():
        assert CoverageReport.objects.filter(owner_id=bob).count() == 2


def test_rls_compute_for_another_user_writes_nothing(history):
    """Even called with Bob's id, Alice's transaction sees none of Bob's points and can't
    replace his rows."""
    with rls_context(history.alice.pk):
        result = coverage.compute_days(history.bob.pk, DAY, DAY)
    assert result.rows == 0
    with as_owner():
        assert CoverageReport.objects.filter(owner=history.bob).count() == 2


def test_coverage_never_reaches_the_public_role():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT has_table_privilege('travel_public', 'history_coveragereport', 'SELECT')"
        )
        assert cursor.fetchone()[0] is False
