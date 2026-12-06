"""Home-period detection (home-history.md §10.1; work-order item 15, D-160).

SYNTHETIC: every site is a small offset from a public city centre (tests/synth/homes.py)."""

import datetime as dt
from zoneinfo import ZoneInfo

import pytest
from django.contrib.gis.geos import Point

from tests.factories import TimelineSegmentFactory, user_with_person
from tests.helpers import as_owner
from tests.synth.homes import DENVER, KANSAS_CITY, TOKYO, WICHITA, Stay, near, nights
from travel.core import jobs
from travel.core.rls import rls_context
from travel.geo.models import GeoNamesPlace
from travel.history import home_detection as detection
from travel.history import home_periods
from travel.history.home_detection import NightLocation, Suggestion
from travel.history.models import DetectionRun, HomePeriod, LocationPoint

CHICAGO = ZoneInfo("America/Chicago")
D0 = dt.date(2021, 1, 1)
HOME_A = near(WICHITA, 800, 300)
HOME_B = near(KANSAS_CITY, -600, 200)
HOME_C = near(DENVER, 400, -900)
STAY = near(DENVER, -3000, 2500)


def d(n: int) -> dt.date:
    return D0 + dt.timedelta(days=n)


# --- Pure steps (no database) --------------------------------------------------------------


def located(plan: list[tuple[int, tuple[float, float] | None]]) -> list[NightLocation]:
    """Night locations from (count, site) pieces in order; site None = unknown nights."""
    out, i = [], 0
    for count, site in plan:
        for _ in range(count):
            if site is not None:
                out.append(NightLocation(d(i), site[0], site[1], 1.0, False))
            i += 1
    return out


def suggest(plan, hints=()):
    nights_ = located(plan)
    total = sum(count for count, _ in plan)
    found, summary = detection.from_nights(nights_, d(0), d(total - 1), list(hints))
    return found, summary


def hotel(i: int) -> tuple[float, float]:
    return near(DENVER, 20_000 + 1000 * i, 0)


def test_night_window_is_local_and_follows_dst():
    # Spring forward (2025-03-09): 01:00 CST to 05:00 CDT is three hours; fall back
    # (2025-11-02): 01:00 CDT to 05:00 CST is five.
    plain = detection.night_window(dt.date(2025, 3, 1), CHICAGO)
    assert plain[1] - plain[0] == 4 * 3600
    assert dt.datetime.fromtimestamp(plain[0], dt.UTC) == dt.datetime(2025, 3, 2, 7, tzinfo=dt.UTC)
    spring = detection.night_window(dt.date(2025, 3, 8), CHICAGO)
    assert spring[1] - spring[0] == 3 * 3600
    autumn = detection.night_window(dt.date(2025, 11, 1), CHICAGO)
    assert autumn[1] - autumn[0] == 5 * 3600
    tokyo = detection.night_window(dt.date(2025, 3, 1), ZoneInfo("Asia/Tokyo"))
    assert dt.datetime.fromtimestamp(tokyo[0], dt.UTC) == dt.datetime(2025, 3, 1, 16, tzinfo=dt.UTC)


def test_one_home_with_travel_interruptions_stays_one_home():
    plan = []
    for month in range(12):
        plan.append((20, HOME_A))
        plan += [(1, hotel(month * 10 + k)) for k in range(8)]  # a different bed every night
        plan.append((2, None))  # nothing recorded
    found, summary = suggest(plan)
    assert [(s.kind, s.valid_from, s.valid_to) for s in found] == [("home", d(0), None)]
    assert found[0].evidence["open_ended"] and found[0].evidence["starts_with_data"]
    assert summary["homes"] == 1 and summary["long_stays"] == 0


def test_moving_house_on_adjacent_nights_is_a_day_precise_boundary():
    found, summary = suggest([(200, HOME_A), (200, HOME_B)])
    assert summary["homes"] == 2
    a, b = found
    assert (a.valid_from, a.valid_to, a.to_precision) == (d(0), d(199), "day")
    assert (b.valid_from, b.from_precision, b.valid_to) == (d(200), "day", None)
    assert detection.metres((a.lon, a.lat), HOME_A) < 50
    assert detection.metres((b.lon, b.lat), HOME_B) < 50


def test_a_move_with_nights_between_is_approximate_with_the_gap_in_evidence():
    found, _ = suggest([(150, HOME_A), (1, hotel(1)), (2, None), (1, hotel(2)), (150, HOME_B)])
    a, b = found
    # The new home starts on its first night; the old one ends the day before.
    assert (a.valid_to, a.to_precision) == (d(153), "approximate")
    assert (b.valid_from, b.from_precision) == (d(154), "approximate")
    assert b.evidence["move_gap"] == {
        "last_night_before": d(149).isoformat(),
        "first_night_here": d(154).isoformat(),
    }


def test_a_long_stay_inside_a_home_is_not_a_move():
    found, summary = suggest([(100, HOME_A), (30, STAY), (100, HOME_A)])
    assert summary == {**summary, "homes": 1, "long_stays": 1}
    home = next(s for s in found if s.kind == "home")
    stay = next(s for s in found if s.kind == "long_stay")
    assert (home.valid_from, home.valid_to) == (d(0), None)
    assert (stay.valid_from, stay.valid_to, stay.from_precision) == (d(100), d(129), "day")


@pytest.mark.parametrize("length", [5, 15, 18, 20])
def test_short_stays_do_not_become_homes(length):
    found, _ = suggest([(100, HOME_A), (length, STAY), (100, HOME_A)])
    assert [(s.kind, s.valid_from, s.valid_to) for s in found] == [("home", d(0), None)]


def test_a_home_the_data_left_long_ago_is_not_open_ended():
    found, _ = suggest([(100, HOME_A), (60, None), (1, hotel(1))])
    assert found[0].valid_to == d(99)
    assert "open_ended" not in found[0].evidence


def test_a_google_home_label_lowers_the_bar_but_never_decides():
    # 15 of every 28 nights at home: 54 %, under the 60 % bar unless Google labels it home.
    plan = ([(15, HOME_A)] + [(1, hotel(i)) for i in range(13)]) * 6
    without, _ = suggest(plan)
    with_hint, _ = suggest(plan, hints=[HOME_A])
    assert without == []
    assert [s.kind for s in with_hint] == ["home"]
    assert with_hint[0].evidence["google_home_hint"] is True
    # A label alone, without the nights, suggests nothing.
    assert suggest([(60, None), (1, HOME_A)], hints=[HOME_A])[0] == []


def test_two_moves_and_a_long_stay_are_all_found():
    """phases.md 2.5's acceptance: a multi-year history with two moves and a long stay."""
    plan = []
    for _ in range(10):  # ten months at A with trips
        plan += [(24, HOME_A), (3, hotel(1)), (3, None)]
    plan += [(250, HOME_B), (40, STAY), (200, HOME_B)]
    plan += [(1, hotel(5)), (1, None), (400, HOME_C)]
    found, summary = suggest(plan)
    assert (summary["homes"], summary["long_stays"]) == (3, 1)
    homes = [s for s in found if s.kind == "home"]
    assert [h.valid_to is None for h in homes] == [False, False, True]
    assert homes[1].valid_from == d(300) and homes[1].from_precision == "approximate"
    assert homes[2].valid_from == d(300 + 490 + 2)
    stay = next(s for s in found if s.kind == "long_stay")
    assert (stay.valid_from, stay.valid_to) == (d(550), d(589))


# --- From points and visits (database) -----------------------------------------------------


def gazetteer(*places):
    with as_owner():
        for i, (where, zone) in enumerate(places):
            GeoNamesPlace.objects.create(
                geonameid=980_000 + i,
                name=f"Synthplace {i}",
                point=Point(*where, srid=4326),
                timezone=zone,
            )


def load(user, samples):
    with as_owner():
        LocationPoint.objects.bulk_create(
            LocationPoint(owner=user, ts=t, geom=Point(*where, srid=4326), source="owntracks")
            for t, where in samples
        )


def detect(user):
    with rls_context(user.pk):
        return home_periods.run(user.pk)


def periods(user, **filters):
    with rls_context(user.pk):
        return list(
            HomePeriod.objects.filter(managed_by=user, **filters).order_by("valid_from", "id")
        )


@pytest.fixture
def user(db):
    with as_owner():
        return user_with_person()


@pytest.mark.django_db
def test_nights_across_dst_changes_are_located(user):
    gazetteer((WICHITA, "America/Chicago"))
    schedule = [Stay(dt.date(2025, 3, 1), dt.date(2025, 3, 15), HOME_A)]
    load(user, nights(schedule, CHICAGO))
    with rls_context(user.pk):
        found = detection.locate_nights(user.pk, dt.date(2025, 3, 1), dt.date(2025, 3, 15))
    assert [n.night for n in found] == [dt.date(2025, 3, i) for i in range(1, 16)]
    assert all(n.share == 1.0 for n in found)  # the 3-hour window of the 8th too
    assert all(detection.metres((n.lon, n.lat), HOME_A) < 40 for n in found)


@pytest.mark.django_db
def test_the_night_is_local_to_where_the_person_is(user):
    """In Tokyo the night is 16:00-20:00 UTC; in UTC terms 01:00-05:00 is the working day,
    when the synthetic person is at the spot 5 km away."""
    gazetteer((TOKYO, "Asia/Tokyo"), (WICHITA, "America/Chicago"))
    home = near(TOKYO, 300, 300)
    schedule = [Stay(d(0), d(59), home)]
    load(user, nights(schedule, ZoneInfo("Asia/Tokyo")))
    summary = detect(user)
    assert summary["homes"] == 1
    (period,) = periods(user)
    assert detection.metres((period.point.x, period.point.y), home) < 50
    assert (period.status, period.source, period.kind) == ("suggested", "detected", "home")


@pytest.mark.django_db
def test_a_timeline_visit_over_the_night_locates_it_without_points(user):
    gazetteer((WICHITA, "America/Chicago"))
    with as_owner():
        for i in range(40):
            evening = dt.datetime.combine(d(i), dt.time(21), tzinfo=CHICAGO)
            TimelineSegmentFactory(
                owner=user,
                start_utc=evening,
                end_utc=evening + dt.timedelta(hours=10),
                geom=Point(*HOME_A, srid=4326),
                semantic_type="INFERRED_HOME",
                utc_offset_min=-360,
            )
    detect(user)
    (period,) = periods(user)
    assert period.evidence["google_home_hint"] is True
    assert period.valid_from == d(0)


@pytest.mark.django_db
def test_detection_from_points_finds_two_moves_and_a_long_stay(user):
    gazetteer(
        (WICHITA, "America/Chicago"), (KANSAS_CITY, "America/Chicago"), (DENVER, "America/Denver")
    )
    denver = ZoneInfo("America/Denver")
    load(user, nights([Stay(d(0), d(119), HOME_A)], CHICAGO, seed=1))
    load(user, nights([Stay(d(120), d(239), HOME_B)], CHICAGO, seed=2))
    load(user, nights([Stay(d(240), d(269), STAY)], denver, seed=3))
    load(user, nights([Stay(d(270), d(359), HOME_B)], CHICAGO, seed=4))
    load(user, nights([Stay(d(360), d(500), HOME_C)], denver, seed=5))
    summary = detect(user)
    assert (summary["homes"], summary["long_stays"], summary["created"]) == (3, 1, 4)
    got = [(p.kind, p.valid_from, p.valid_to) for p in periods(user)]
    assert got == [
        ("home", d(0), d(119)),
        ("home", d(120), d(359)),
        ("long_stay", d(240), d(269)),
        ("home", d(360), None),
    ]
    with rls_context(user.pk):
        run = DetectionRun.objects.get(owner=user)
    assert run.params["kind"] == "home_periods" and run.finished_at is not None


# --- Writing suggestions: idempotent, and the user's word wins (rule 7) --------------------


def suggestion(site, first, last, kind="home"):
    return Suggestion(kind, site[0], site[1], first, last, "day", "day", {"algorithm": "test"})


def write(user, found):
    with rls_context(user.pk):
        return home_periods.write_suggestions(user.pk, user.person_id, found)


@pytest.mark.django_db
def test_writing_the_same_suggestions_again_changes_nothing(user):
    found = [suggestion(HOME_A, d(0), d(99)), suggestion(HOME_B, d(100), None)]
    assert write(user, found).created == 2
    ids = [p.pk for p in periods(user)]
    again = write(user, found)
    assert (again.created, again.updated, again.unchanged, again.removed) == (0, 0, 2, 0)
    # A small shift in the data updates the same row rather than adding one.
    moved = write(user, [suggestion(HOME_A, d(0), d(102)), suggestion(HOME_B, d(103), None)])
    assert (moved.created, moved.updated) == (0, 2)
    assert [p.pk for p in periods(user)] == ids
    assert periods(user)[0].valid_to == d(102)
    # A suggestion the data no longer supports goes away.
    gone = write(user, [suggestion(HOME_A, d(0), d(102))])
    assert (gone.removed, gone.unchanged) == (1, 1)


@pytest.mark.django_db
def test_confirmed_edited_and_manual_periods_are_never_touched(user):
    write(user, [suggestion(HOME_A, d(0), d(99)), suggestion(HOME_B, d(100), None)])
    a, _b = periods(user)
    with rls_context(user.pk):
        HomePeriod.objects.filter(pk=a.pk).update(status="confirmed", label="Edited")
        HomePeriod.objects.create(
            person_id=user.person_id,
            managed_by=user,
            address="Synthetic manual home",
            valid_from=d(100),
            valid_to=None,
        )
    result = write(user, [suggestion(HOME_A, d(0), d(120)), suggestion(HOME_B, d(121), None)])
    # The confirmed one covers the first; the manual one covers every day of the second.
    assert result.skipped_confirmed == 2 and result.removed == 1
    rows = periods(user)
    assert [(p.status, p.label, p.valid_to) for p in rows] == [
        ("confirmed", "Edited", d(99)),
        ("confirmed", "", None),
    ]


@pytest.mark.django_db
def test_a_rejected_suggestion_is_not_suggested_again_unchanged(user):
    write(user, [suggestion(HOME_A, d(0), d(99))])
    (a,) = periods(user)
    with rls_context(user.pk):
        HomePeriod.objects.filter(pk=a.pk).update(status="rejected")
    assert write(user, [suggestion(HOME_A, d(2), d(97))]).skipped_rejected == 1
    assert periods(user, status="suggested") == []
    # Materially different evidence (a year longer) is a new suggestion.
    assert write(user, [suggestion(HOME_A, d(0), d(465))]).created == 1


@pytest.mark.django_db(transaction=True)
def test_the_job_runs_for_every_member_and_is_idempotent():
    with as_owner():
        alice = user_with_person()
    gazetteer((WICHITA, "America/Chicago"))
    load(alice, nights([Stay(d(0), d(59), HOME_A)], CHICAGO))
    assert "home_periods" in jobs.REGISTRY and jobs.REGISTRY["home_periods"].scheduled
    first = jobs.run_job("home_periods")
    assert first.failed == 0
    second = jobs.run_job("home_periods")
    assert second.failed == 0
    rows = periods(alice)
    assert len(rows) == 1 and rows[0].status == "suggested"
