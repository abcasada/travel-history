"""The bake-off's trip comparison (tracking.md §9.3, work-order item 22, D-250) on SYNTHETIC
histories: detection per source over the same window, trips one source misses, boundary
differences over 30 minutes, DST, the shared span, and that it writes nothing."""

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from tests.factories import user_with_person
from tests.helpers import as_owner
from tests.synth.trips import HOME, KANSAS_CITY, Story, at, confirmed_home, offset
from travel.core.rls import rls_context
from travel.history import trip_comparison as tc
from travel.history.models import DetectionRun
from travel.trips.models import Trip

pytestmark = pytest.mark.django_db

FAR = offset(HOME, 0, 130_000)  # 130 km north: a day trip's distance


@pytest.fixture
def user(db):
    with as_owner():
        return user_with_person(display_name="Synthetic traveller")


def every(timeline: bool) -> int:
    # The tracker logs every 10 minutes while still; Google's visits mark their own ends.
    return 30 if timeline else 10


def home(story: Story, first: int, last: int, *, timeline: bool) -> None:
    for day in range(first, last + 1):
        story.stay(
            at(day, 0),
            at(day, 23.99),
            HOME,
            visit=timeline,
            place_id="home-synthetic",
            every_min=every(timeline),
        )


def overnight(story: Story, day: int, leave: float, back: float, *, timeline: bool) -> None:
    """Home until `leave` on `day`, three hours' drive to Kansas City, a night there, back
    home at `back` the next day."""
    drive = "IN_PASSENGER_VEHICLE" if timeline else None
    n = every(timeline)
    story.stay(at(day, 0), at(day, leave), HOME, visit=timeline, every_min=n)
    story.move(at(day, leave), at(day, leave + 3), HOME, KANSAS_CITY, activity=drive)
    story.stay(at(day, leave + 3), at(day + 1, back - 3), KANSAS_CITY, visit=timeline)
    story.move(at(day + 1, back - 3), at(day + 1, back), KANSAS_CITY, HOME, activity=drive)
    story.stay(at(day + 1, back), at(day + 1, 23.99), HOME, visit=timeline, every_min=n)


def day_trip(story: Story, day: int, *, timeline: bool) -> None:
    drive = "IN_PASSENGER_VEHICLE" if timeline else None
    n = every(timeline)
    story.stay(at(day, 0), at(day, 8), HOME, visit=timeline, every_min=n)
    story.move(at(day, 8), at(day, 10), HOME, FAR, activity=drive)
    story.stay(at(day, 10), at(day, 14), FAR, visit=timeline)
    story.move(at(day, 14), at(day, 16), FAR, HOME, activity=drive)
    story.stay(at(day, 16), at(day, 23.99), HOME, visit=timeline, every_min=n)


def two_sources(user) -> None:
    """March 2025: both sources see the trip on the 3rd (tracking's departure 20 min later)
    and the one on the 12th (tracking's return 2 h later); only Google sees the day trip on
    the 8th, only tracking the one on the 15th."""
    confirmed_home(user)
    google, tracking = Story(user), Story(user)
    for story, timeline, src in ((google, True, "google_raw"), (tracking, False, "owntracks")):
        late = 0 if timeline else 1 / 3
        back = 12 if timeline else 14
        home(story, 1, 2, timeline=timeline)
        overnight(story, 3, 8 + late, 12, timeline=timeline)
        home(story, 5, 7, timeline=timeline)
        if timeline:
            day_trip(story, 8, timeline=True)
        else:
            home(story, 8, 8, timeline=False)
        home(story, 9, 11, timeline=timeline)
        overnight(story, 12, 8, back, timeline=timeline)
        home(story, 14, 14, timeline=timeline)
        if timeline:
            home(story, 15, 15, timeline=True)
        else:
            day_trip(story, 15, timeline=False)
        home(story, 16, 20, timeline=timeline)
        story.save(source=src)


def compare(user, first=dt.date(2025, 3, 1), last=dt.date(2025, 3, 20)):
    with rls_context(user.pk):
        return tc.compare(user.pk, user.person_id, first, last)


def test_trips_are_matched_and_misses_and_boundary_deltas_reported(user):
    two_sources(user)
    result = compare(user)
    assert result.status == "ok"
    statuses = [(r.status, r.google[0].start_date if r.google else None) for r in result.rows]
    assert [s for s, _ in statuses] == ["matched", "only_google", "matched", "only_tracking"]
    first, missed, second, extra = result.rows
    assert first.start_delta_s == 20 * 60 and abs(first.end_delta_s) < 60
    assert not first.boundary_differs  # 20 minutes is within the 30
    assert missed.google[0].kind == "day" and missed.tracking == []
    assert abs(second.start_delta_s) < 60 and second.end_delta_s == 2 * 3600
    assert second.boundary_differs
    assert extra.google == [] and extra.tracking[0].kind == "day"
    assert result.count("only_google") == 1 and result.count("only_tracking") == 1
    assert result.boundary_differences == 1


def test_the_comparison_writes_nothing(user):
    two_sources(user)
    compare(user)
    with as_owner():
        assert not Trip.objects.filter(owner=user).exists()
        assert not DetectionRun.objects.filter(owner=user).exists()


def test_the_range_selects_the_rows_touching_it(user):
    two_sources(user)
    result = compare(user, dt.date(2025, 3, 8), dt.date(2025, 3, 8))
    assert [r.status for r in result.rows] == ["only_google"]


def test_trips_reaching_outside_the_shared_span_are_not_compared(user):
    """Google's trip on the 3rd began before the tracker's first point (on the 4th, at the
    hotel): it isn't a trip the tracker missed."""
    confirmed_home(user)
    google, tracking = Story(user), Story(user)
    home(google, 1, 2, timeline=True)
    overnight(google, 3, 8, 12, timeline=True)
    home(google, 5, 10, timeline=True)
    google.save()
    tracking.stay(at(4, 6), at(4, 9), KANSAS_CITY, visit=False)
    tracking.move(at(4, 9), at(4, 12), KANSAS_CITY, HOME, activity=None)
    home(tracking, 5, 10, timeline=False)
    tracking.save(source="colota")
    result = compare(user)
    assert [r.status for r in result.rows] == ["outside"]
    assert result.rows[0].start_delta_s is None
    assert result.count("only_google") == 0


def test_without_tracking_or_a_home_there_is_nothing_to_compare(user):
    story = Story(user)
    home(story, 1, 5, timeline=True)
    story.save()
    assert compare(user).status == "no_tracking"
    tracking = Story(user)
    home(tracking, 1, 5, timeline=False)
    tracking.save(source="overland")
    assert compare(user).status == "no_home_reference"


def test_sources_that_never_ran_together_do_not_overlap(user):
    confirmed_home(user)
    google, tracking = Story(user), Story(user)
    home(google, 1, 5, timeline=True)
    google.save()
    home(tracking, 10, 15, timeline=False)
    tracking.save(source="owntracks")
    assert compare(user).status == "no_overlap"


def test_another_users_history_is_invisible_to_the_comparison(user):
    """Row-level security: even naming another owner's id, a caller's comparison reads none of
    their history (it runs as the caller under travel_app)."""
    two_sources(user)
    with as_owner():
        other = user_with_person(display_name="Synthetic other")
    with rls_context(other.pk):
        result = tc.compare(user.pk, user.person_id, dt.date(2025, 3, 1), dt.date(2025, 3, 20))
    assert result.status == "no_tracking"


# --- Matching rules (no database) --------------------------------------------------------------

CHICAGO = "America/Chicago"


def span(source, start, end, tz=CHICAGO, kind="overnight"):
    return tc.TripSpan(
        source=source,
        kind=kind,
        start=start.timestamp(),
        end=end.timestamp(),
        start_tz=tz,
        end_tz=tz,
        start_known=True,
        end_known=True,
        nights_away=1,
        max_distance_km=300.0,
    )


def local(*args):
    return dt.datetime(*args, tzinfo=ZoneInfo(CHICAGO))


def test_a_trip_across_a_dst_change_has_no_phantom_hour():
    """US clocks went forward on 2025-03-09: deltas are absolute time, local dates follow
    the zone."""
    g = span("google", local(2025, 3, 8, 9, 0), local(2025, 3, 10, 18, 0))
    k = span("tracking", local(2025, 3, 8, 9, 10), local(2025, 3, 10, 18, 25))
    (row,) = tc.match([g], [k])
    assert row.status == "matched"
    assert (row.start_delta_s, row.end_delta_s) == (600, 1500)
    assert not row.boundary_differs
    assert (k.start_date, k.end_date) == (dt.date(2025, 3, 8), dt.date(2025, 3, 10))
    # 18:25 CDT is 23:25 UTC: still the 10th locally.
    assert k.local(k.end, k.end_tz).utcoffset() == dt.timedelta(hours=-5)


def test_a_boundary_difference_is_over_thirty_minutes():
    g = span("google", local(2025, 6, 1, 9), local(2025, 6, 2, 18))
    exactly = span("tracking", local(2025, 6, 1, 9, 30), local(2025, 6, 2, 18))
    more = span("tracking", local(2025, 6, 1, 9, 31), local(2025, 6, 2, 18))
    assert not tc.match([g], [exactly])[0].boundary_differs
    assert tc.match([g], [more])[0].boundary_differs


def test_one_trip_against_two_is_a_split_and_touching_trips_do_not_match():
    g = span("google", local(2025, 6, 1, 9), local(2025, 6, 5, 18))
    k1 = span("tracking", local(2025, 6, 1, 9), local(2025, 6, 2, 12))
    k2 = span("tracking", local(2025, 6, 3, 9), local(2025, 6, 5, 18))
    (row,) = tc.match([g], [k1, k2])
    assert row.status == "split" and row.start_delta_s == 0 and row.end_delta_s == 0
    after = span("tracking", local(2025, 6, 5, 18), local(2025, 6, 6, 18))
    rows = tc.match([g], [after])
    assert [r.status for r in rows] == ["only_google", "only_tracking"]
