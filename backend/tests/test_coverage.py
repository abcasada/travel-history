"""Daily coverage for the bake-off (work-order item 12, tracking.md §9.3, D-140).

SYNTHETIC: points sit at a public city centre (tests.factories.WICHITA)."""

import datetime as dt
import time
from zoneinfo import ZoneInfo

import pytest
from django.contrib.gis.geos import Point
from django.core.management import call_command
from django.db import connection
from django.utils import timezone

from tests.factories import WICHITA, TimelineSegmentFactory, UserFactory, user_with_person
from tests.helpers import as_owner
from travel.accounts.models import Role, UserPreference
from travel.core import jobs
from travel.core.rls import rls_context
from travel.geo.models import GeoNamesPlace
from travel.history import coverage
from travel.history.models import CoverageReport, HomePeriod, LocationPoint

pytestmark = pytest.mark.django_db
CHICAGO = ZoneInfo("America/Chicago")
NOW = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
FAR = Point(WICHITA.x + 0.05, WICHITA.y, srid=4326)  # about 4.4 km east


def add_points(owner, times, source="owntracks", geom=WICHITA):
    with as_owner():
        LocationPoint.objects.bulk_create(
            LocationPoint(owner=owner, ts=t, geom=geom, source=source) for t in times
        )


def every(start: dt.datetime, end: dt.datetime, step: dt.timedelta) -> list[dt.datetime]:
    out, t = [], start
    while t < end:
        out.append(t)
        t += step
    return out


def make_user(**kwargs):
    with as_owner():
        return UserFactory(**kwargs)


def set_zone(user, name="America/Chicago"):
    with as_owner():
        UserPreference.objects.create(user=user, key="time_zone", value=name)


def compute(user, first, last=None, now=NOW):
    with rls_context(user.pk):
        return coverage.compute_days(user.pk, first, last or first, now=now)


def rows(user, day=None) -> dict[str, CoverageReport]:
    with as_owner():
        qs = CoverageReport.objects.filter(owner=user)
        if day:
            qs = qs.filter(day=day)
        return {r.source: r for r in qs}


def local(day: dt.date, hour: int, minute: int = 0, zone=CHICAGO) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(hour, minute), tzinfo=zone)


@pytest.mark.parametrize(
    ("day", "hours"),
    [(dt.date(2026, 3, 8), 23), (dt.date(2026, 11, 1), 25), (dt.date(2026, 6, 1), 24)],
)
def test_a_dst_change_day_has_23_or_25_hours(day, hours):
    user = make_user()
    set_zone(user)
    start, end = coverage.day_bounds(day, CHICAGO)
    add_points(user, every(start, end, dt.timedelta(minutes=30)))
    compute(user, day)
    row = rows(user, day)["owntracks"]
    assert (row.tz, row.tz_source) == ("America/Chicago", "account")
    assert row.day_start == start
    assert row.hours_in_day == hours
    assert row.points == hours * 2
    assert row.hours_with_points == row.hours_covered == hours
    assert row.empty_hours == []
    assert row.longest_gap_s == 1800


def test_empty_hours_count_from_the_local_midnight_on_the_fall_back_day():
    """On 2026-11-01 the 01:00 local hour happens twice; hours are counted from midnight, so
    the second 01:00 (CST) is hour 2, not a repeat of hour 1."""
    user = make_user()
    set_zone(user)
    day = dt.date(2026, 11, 1)
    start, end = coverage.day_bounds(day, CHICAGO)
    times = [
        t
        for t in every(start, end, dt.timedelta(minutes=20))
        if not (start + dt.timedelta(hours=2) <= t < start + dt.timedelta(hours=3))
    ]
    add_points(user, times)
    compute(user, day)
    row = rows(user, day)["owntracks"]
    assert row.empty_hours == [2]
    assert row.hours_with_points == 24
    second_one_am = (start + dt.timedelta(hours=2)).astimezone(CHICAGO)
    assert (second_one_am.hour, second_one_am.utcoffset()) == (1, dt.timedelta(hours=-6))


def test_counts_gaps_and_groups():
    user = make_user()
    set_zone(user)
    day = dt.date(2026, 6, 1)
    add_points(user, [local(day, 8), local(day, 8, 30), local(day, 12)], "owntracks")
    add_points(user, [local(day, 9)], "colota")
    add_points(user, [local(day, 10)], "google_raw", geom=FAR)
    add_points(user, [local(day, 20)], "google_path")  # moved since 10:00: not stationary
    compute(user, day)
    got = rows(user, day)
    assert set(got) == {"owntracks", "colota", "google_raw", "google_path", "google", "tracking"}
    own = got["owntracks"]
    assert (own.points, own.hours_with_points) == (3, 2)
    assert own.empty_hours == [h for h in range(24) if h not in (8, 12)]
    assert own.longest_gap_s == 12 * 3600  # 12:00 to midnight
    # 08:30 -> 12:00 at the same place is a stationary stretch: hours 8-12 are covered.
    assert own.hours_covered == 5
    tracking = got["tracking"]
    assert (tracking.points, tracking.hours_with_points) == (4, 3)
    google = got["google"]
    assert (google.points, google.hours_with_points, google.hours_covered) == (2, 2, 2)
    assert google.longest_gap_s == 10 * 3600  # 10:00 to 20:00


def test_points_far_apart_or_hours_apart_are_not_stationary():
    user = make_user()
    set_zone(user)
    day = dt.date(2026, 6, 1)
    add_points(user, [local(day, 1)], geom=WICHITA)
    add_points(user, [local(day, 4)], geom=FAR)  # moved: not stationary
    add_points(user, [local(day, 23, 59)], geom=FAR)  # same place, but > 12 h later
    compute(user, day)
    assert rows(user, day)["owntracks"].hours_covered == 3


def test_google_segments_cover_hours_without_points():
    user = make_user()
    set_zone(user)
    day = dt.date(2026, 6, 1)
    with as_owner():
        TimelineSegmentFactory(owner=user, start_utc=local(day, 9), end_utc=local(day, 13, 30))
        TimelineSegmentFactory(
            owner=user, kind="memory", start_utc=local(day, 0), end_utc=local(day, 23)
        )
    compute(user, day)
    google = rows(user, day)["google"]
    assert (google.points, google.hours_with_points) == (0, 0)
    assert google.hours_covered == 5  # 09 to 13; memories don't count
    assert google.longest_gap_s == 24 * 3600


def test_recomputing_is_idempotent_and_drops_stale_rows():
    user = make_user()
    set_zone(user)
    day = dt.date(2026, 6, 1)
    add_points(user, [local(day, 8)], "owntracks")
    add_points(user, [local(day, 9)], "google_raw")
    compute(user, day)
    first = {s: (r.points, r.empty_hours, r.hours_covered) for s, r in rows(user).items()}
    compute(user, day)
    compute(user, day - dt.timedelta(days=3), day + dt.timedelta(days=3))
    assert {s: (r.points, r.empty_hours, r.hours_covered) for s, r in rows(user).items()} == first
    with as_owner():
        assert CoverageReport.objects.filter(owner=user).count() == 4
        LocationPoint.objects.filter(owner=user, source="google_raw").delete()
    compute(user, day)
    assert set(rows(user)) == {"owntracks", "tracking"}


def test_days_not_yet_over_in_their_zone_are_left_alone():
    user = make_user()
    set_zone(user)
    day = dt.date(2026, 6, 1)
    add_points(user, [local(day, 8)])
    _, end = coverage.day_bounds(day, CHICAGO)
    assert compute(user, day, now=end - dt.timedelta(minutes=1)).days == 0
    assert rows(user) == {}
    assert compute(user, day, now=end).days == 1


def test_zone_comes_from_home_then_points_then_account_then_utc():
    with as_owner():
        user = user_with_person()
        GeoNamesPlace.objects.create(
            geonameid=990001, name="Synthville", point=WICHITA, timezone="America/Chicago"
        )
        GeoNamesPlace.objects.create(
            geonameid=990002,
            name="Synthburg",
            point=Point(13.40, 52.52, srid=4326),
            timezone="Europe/Berlin",
        )
        HomePeriod.objects.create(
            person=user.person,
            managed_by=user,
            point=Point(13.40, 52.52, srid=4326),
            address="",
            valid_from=dt.date(2026, 6, 1),
            valid_to=dt.date(2026, 6, 1),
        )
    days = [dt.date(2026, 6, d) for d in (1, 2, 3)]
    for day in days[:2]:
        add_points(user, [dt.datetime.combine(day, dt.time(12), tzinfo=dt.UTC)])
    # Day 3's point is in the middle of the ocean: no town nearby.
    add_points(user, [dt.datetime(2026, 6, 3, 12, tzinfo=dt.UTC)], geom=Point(-40, 30, srid=4326))
    compute(user, days[0], days[-1])
    got = {d: rows(user, d)["owntracks"] for d in days}
    assert (got[days[0]].tz, got[days[0]].tz_source) == ("Europe/Berlin", "home")
    assert (got[days[1]].tz, got[days[1]].tz_source) == ("America/Chicago", "points")
    assert (got[days[2]].tz, got[days[2]].tz_source) == ("UTC", "utc")
    set_zone(user, "Asia/Tokyo")
    compute(user, days[2])
    assert rows(user, days[2])["owntracks"].tz_source == "account"


def test_summary_applies_the_95_percent_rule():
    def row(day, source, hours):
        return CoverageReport(day=day, source=source, hours_covered=hours)

    base = dt.date(2026, 1, 1)
    data = [row(base - dt.timedelta(days=1), "google", 24)]  # before tracking started
    for i in range(30):
        d = base + dt.timedelta(days=i)
        data.append(row(d, "google", 20))
        if i != 5:  # the tracker missed day 5 entirely
            data.append(row(d, "tracking", 22 if i else 10))
    summary = coverage.summarize(data)
    assert summary.first_tracking_day == base
    assert (summary.days_compared, summary.days_tracking_ok) == (30, 28)
    assert summary.share == pytest.approx(28 / 30)
    assert not summary.meets_rule
    assert coverage.summarize([row(base, "google", 3)]).days_compared == 0
    good = [row(base + dt.timedelta(days=i), "tracking", 24) for i in range(28)]
    assert coverage.summarize(good).meets_rule


@pytest.mark.django_db(transaction=True)
def test_nightly_job_covers_recent_days_of_every_admin_and_member(monkeypatch):
    with as_owner():
        alice = UserFactory()
        admin = UserFactory(role=Role.ADMIN)
        viewer = UserFactory(role=Role.VIEWER)
    yesterday = timezone.now().astimezone(dt.UTC).date() - dt.timedelta(days=1)
    noon = dt.datetime.combine(yesterday, dt.time(12), tzinfo=dt.UTC)
    for user in (alice, admin, viewer):
        add_points(user, [noon])
    summary = jobs.run_job("coverage_reports")
    assert (summary.users, summary.failed) == (2, 0)
    assert set(rows(alice, yesterday)) == {"owntracks", "tracking"}
    assert set(rows(admin, yesterday)) == {"owntracks", "tracking"}
    assert rows(viewer) == {}
    jobs.run_job("coverage_reports")  # idempotent
    with as_owner():
        assert CoverageReport.objects.filter(owner=alice).count() == 2


@pytest.mark.django_db(transaction=True)
def test_backfill_command_covers_a_range_for_one_user():
    with as_owner():
        alice = UserFactory()
        bob = UserFactory()
    day = dt.date(2025, 1, 10)
    for user in (alice, bob):
        add_points(user, [dt.datetime.combine(day, dt.time(12), tzinfo=dt.UTC)])
    call_command(
        "coverage_backfill", "--from", "2024-01-01", "--to", "2025-12-31", "--user", str(alice.pk)
    )
    assert set(rows(alice, day)) == {"owntracks", "tracking"}
    assert rows(bob) == {}


@pytest.mark.slow
def test_backfill_of_years_of_history_is_fast():
    """Measured for D-140: about 10 years of Google points every 10 min while awake plus six
    weeks of a tracker every 30 s (the shape of a real Timeline plus a bake-off)."""
    user = make_user()
    set_zone(user)
    first = dt.date(2016, 1, 1)
    last = dt.date(2025, 12, 31)
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO history_locationpoint (owner_id, ts, geom, source, received_at)
            SELECT %s, t, ST_SetSRID(ST_MakePoint(-97.3375 + (random() - 0.5) * 0.01,
                                                  37.6922 + (random() - 0.5) * 0.01), 4326),
                   'google_raw', now()
              FROM generate_series(%s::timestamptz, %s::timestamptz, interval '10 minutes') t
             WHERE extract(hour FROM t AT TIME ZONE 'America/Chicago') BETWEEN 7 AND 22
            """,
            [
                user.pk,
                dt.datetime(2016, 1, 1, tzinfo=dt.UTC),
                dt.datetime(2026, 1, 1, tzinfo=dt.UTC),
            ],
        )
        cursor.execute(
            """
            INSERT INTO history_locationpoint (owner_id, ts, geom, source, received_at)
            SELECT %s, t, ST_SetSRID(ST_MakePoint(-97.3375, 37.6922), 4326), 'owntracks', now()
              FROM generate_series(%s::timestamptz, %s::timestamptz, interval '30 seconds') t
            """,
            [
                user.pk,
                dt.datetime(2025, 11, 1, tzinfo=dt.UTC),
                dt.datetime(2025, 12, 13, tzinfo=dt.UTC),
            ],
        )
        cursor.execute("SELECT count(*) FROM history_locationpoint WHERE owner_id = %s", [user.pk])
        (count,) = cursor.fetchone()
    started = time.monotonic()
    total = 0
    for lo, hi in coverage.iter_chunks(first, last, coverage.CHUNK_DAYS):
        with rls_context(user.pk):
            total += coverage.compute_days(user.pk, lo, hi, now=NOW).days
    elapsed = time.monotonic() - started
    print(f"backfill: {count} points, {total} days, {elapsed:.1f} s")
    assert total == (last - first).days + 1
    assert elapsed < 300


def test_an_import_refreshes_the_days_it_touched(monkeypatch):
    from travel.history import importers
    from travel.history.models import ImportBatch
    from travel.history.tasks import refresh_coverage

    user = make_user()
    set_zone(user)
    day = dt.date(2026, 6, 1)
    with as_owner():
        batch = ImportBatch.objects.create(owner=user, kind=ImportBatch.Kind.GOOGLE_TIMELINE)
        LocationPoint.objects.create(
            owner=user, ts=local(day, 9), geom=WICHITA, source="google_raw", import_batch=batch
        )
    deferred = []
    monkeypatch.setitem(importers._REGISTRY, ImportBatch.Kind.GOOGLE_TIMELINE, lambda b: {})
    monkeypatch.setattr(refresh_coverage, "defer", lambda **kw: deferred.append(kw))
    importers.run(batch.pk, user.pk)
    assert deferred == [{"owner_id": user.pk, "batch_id": batch.pk}]
    result = coverage.refresh_after_import(user.pk, batch.pk)
    assert result.days >= 1
    assert rows(user, day)["google"].points == 1
