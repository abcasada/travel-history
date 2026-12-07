"""Trip auto-detection (trip-detection.md §11, work-order item 18, D-200) on SYNTHETIC
histories: overnight trips, day trips, legs and stops, flights, home moves, and what a re-run
may and may not change (rules 5-7)."""

import datetime as dt
import json

import pytest
from django.db import connection, transaction

from tests.factories import user_with_person
from tests.flight_data import load_reference
from tests.helpers import as_owner
from tests.synth import timeline as synth
from tests.synth.trips import (
    DEN,
    DENVER,
    HOME,
    KANSAS_CITY,
    MCI,
    NEW_HOME,
    Story,
    at,
    confirmed_home,
    home_days,
    offset,
    overnight_trip,
)
from travel.core.rls import rls_context
from travel.flights import dedupe, grouping
from travel.flights.models import FlightLink, FlightRecord
from travel.geo.models import Airport
from travel.history import importers, rawstore
from travel.history import trip_detection as detection
from travel.history.models import HomePeriod, ImportBatch, LocationPoint, TimelineSegment
from travel.trips import candidates, detected, services
from travel.trips.models import (
    Leg,
    RejectedCandidate,
    ReviewFlag,
    Route,
    Stop,
    Trip,
    TripDetection,
    TripParticipant,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def user(db):
    with as_owner():
        return user_with_person(display_name="Synthetic traveller")


def run(user, first=None, last=None):
    with rls_context(user.pk):
        return detected.run(user.pk, first, last)


def trips(user, **filters):
    with rls_context(user.pk):
        return list(Trip.objects.filter(owner=user, **filters).order_by("start_date", "pk"))


def legs_of(user, trip):
    with rls_context(user.pk):
        return list(Leg.objects.filter(trip=trip).order_by("sequence"))


def stops_of(user, trip):
    with rls_context(user.pk):
        return list(Stop.objects.filter(trip=trip).order_by("arrive_utc", "pk"))


def detection_of(user, trip):
    with rls_context(user.pk):
        return TripDetection.objects.get(trip=trip)


def week_with_trip(user, day=3):
    confirmed_home(user)
    story = Story(user)
    home_days(story, 1, day - 1)
    overnight_trip(story, day)
    home_days(story, day + 2, day + 4)
    return story.save()


# --- Settings ----------------------------------------------------------------------------------


def test_settings_come_from_the_preference_and_ignore_nonsense():
    s = detection.parse_settings(
        {
            "home_radius_m": 1500,
            "day_trip_min_km": "far",
            "stay_min_minutes": 0,
            "night_start": "00:30",
            "night_end": "04:30",
            "unknown": 1,
        }
    )
    assert s.home_radius_m == 1500.0
    assert s.day_trip_min_km == 80.5 and s.stay_min_minutes == 20.0
    assert (s.night_start, s.night_end) == (dt.time(0, 30), dt.time(4, 30))
    assert detection.parse_settings(None) == detection.Settings()
    backwards = detection.parse_settings({"night_start": "05:00", "night_end": "01:00"})
    assert backwards.night_start == dt.time(1)


# --- Overnight trips ---------------------------------------------------------------------------


def test_an_overnight_trip_becomes_one_private_candidate(user):
    week_with_trip(user)
    summary = run(user)
    assert summary["created"] == 1, summary
    (trip,) = trips(user)
    assert trip.status == "candidate" and trip.source == "detected"
    assert trip.visibility == "private" and not trip.locked and trip.edited_in_app_at is None
    assert (trip.start_date, trip.end_date) == (dt.date(2025, 3, 3), dt.date(2025, 3, 4))
    assert trip.title.startswith("Trip ")
    legs = legs_of(user, trip)
    assert [g.mode for g in legs] == ["drive", "walk", "drive"]
    assert legs[0].start_utc == at(3, 8) and legs[-1].end_utc == at(4, 12)
    assert all(g.source_segments for g in legs)
    stops = stops_of(user, trip)
    assert [s.kind for s in stops] == ["visit", "lodging"]
    assert legs[0].destination_stop_id == stops[0].pk
    assert legs[1].origin_stop_id == stops[0].pk and legs[1].destination_stop_id == stops[1].pk
    assert legs[2].origin_stop_id == stops[1].pk and legs[2].destination_stop_id is None
    assert all(s.source_segment_id for s in stops)
    with rls_context(user.pk):
        # The history's own line, version 1 (item 24 map-matches drive legs after confirming).
        routes = [Route.objects.get(pk=g.current_route_id) for g in legs]
        assert {r.kind for r in routes} == {"gps"} and {r.version for r in routes} == {1}
        assert TripParticipant.objects.filter(trip=trip, person_id=user.person_id).exists()
        assert trip.detection_fingerprint == detection.fingerprint(
            user.pk, at(3, 8).timestamp(), at(4, 12).timestamp()
        )
    det = detection_of(user, trip)
    assert det.kind == "overnight"
    assert det.evidence["nights_away"] == 1 and det.evidence["start"] == "home"
    assert det.evidence["max_distance_km"] > 200
    assert "lon" not in str(det.evidence) and "lat" not in str(det.evidence)


def test_a_second_run_changes_nothing(user):
    week_with_trip(user)
    run(user)
    (trip,) = trips(user)
    before = [g.pk for g in legs_of(user, trip)], [s.pk for s in stops_of(user, trip)]
    summary = run(user)
    assert summary["unchanged"] == 1 and summary["created"] == summary["rebuilt"] == 0
    (again,) = trips(user)
    assert again.pk == trip.pk
    assert ([g.pk for g in legs_of(user, again)], [s.pk for s in stops_of(user, again)]) == before


def test_without_a_confirmed_home_nothing_is_detected(user):
    week_with_trip(user)
    with as_owner():
        HomePeriod.objects.filter(person_id=user.person_id).update(status="suggested")
    summary = run(user)
    assert summary["no_home_reference"] and summary["created"] == 0
    assert trips(user) == []


def test_a_long_stay_counts_as_home(user):
    confirmed_home(
        user,
        where=KANSAS_CITY,
        valid_from=dt.date(2025, 3, 1),
        valid_to=dt.date(2025, 3, 31),
        kind="long_stay",
        overlap_allowed=True,
    )
    week_with_trip(user)
    assert run(user)["created"] == 0  # the hotel night is at the long stay


def test_driving_past_home_does_not_end_the_trip(user):
    confirmed_home(user)
    story = Story(user)
    home_days(story, 1, 2)
    story.stay(at(3, 0), at(3, 8), HOME, place_id="home-synthetic")
    story.move(at(3, 8), at(3, 11), HOME, KANSAS_CITY)
    story.stay(at(3, 11), at(4, 9), KANSAS_CITY, place_id="hotel")
    # Back through town without stopping, on to Denver.
    story.move(at(4, 9), at(4, 11.99), KANSAS_CITY, offset(HOME, 300, 0), every_min=5)
    story.move(at(4, 12), at(4, 20), offset(HOME, 300, 0), DENVER, every_min=5)
    story.stay(at(4, 20), at(5, 9), DENVER, place_id="hotel-2")
    story.move(at(5, 9), at(5, 17), DENVER, HOME)
    story.stay(at(5, 17), at(5, 23.99), HOME, place_id="home-synthetic")
    home_days(story, 6, 7)
    story.save()
    run(user)
    (trip,) = trips(user)
    assert detection_of(user, trip).evidence["nights_away"] == 2
    assert (trip.start_date, trip.end_date) == (dt.date(2025, 3, 3), dt.date(2025, 3, 5))


# --- Day trips -------------------------------------------------------------------------------


def day_out(user, where, leave, back, stay_hours=3.0, day=3):
    confirmed_home(user)
    story = Story(user)
    home_days(story, 1, day - 1)
    story.stay(at(day, 0), at(day, leave), HOME, place_id="home-synthetic")
    drive = (back - leave - stay_hours) / 2
    story.move(at(day, leave), at(day, leave + drive), HOME, where)
    story.stay(at(day, leave + drive), at(day, leave + drive + stay_hours), where, place_id="x")
    story.move(at(day, back - drive), at(day, back), where, HOME)
    story.stay(at(day, back), at(day, 23.99), HOME, place_id="home-synthetic")
    home_days(story, day + 1, day + 2)
    story.save()


def test_a_long_day_trip_is_detected(user):
    day_out(user, offset(HOME, 0, 120_000), 8, 17)
    run(user)
    (trip,) = trips(user)
    det = detection_of(user, trip)
    assert det.kind == "day" and det.evidence["nights_away"] == 0
    assert trip.start_date == trip.end_date == dt.date(2025, 3, 3)
    assert trip.title.startswith("Day trip")
    assert [g.mode for g in legs_of(user, trip)] == ["drive", "drive"]


def test_short_or_near_outings_stay_raw_history(user):
    day_out(user, offset(HOME, 0, 40_000), 8, 18)  # 40 km: too near
    assert run(user)["created"] == 0


def test_a_far_outing_shorter_than_the_minimum_is_not_a_trip(user):
    from travel.accounts.models import UserPreference

    with as_owner():
        UserPreference.objects.create(
            user=user, key="trip_detection", value={"day_trip_min_hours": 10}
        )
    day_out(user, offset(HOME, 0, 120_000), 8, 17)  # 9 hours
    assert run(user)["created"] == 0


# --- Raw points only (no Timeline segments) -----------------------------------------------------


def test_points_alone_give_stays_and_speed_based_modes(user):
    confirmed_home(user)
    story = Story(user)
    for day in (1, 2, 5, 6):
        story.stay(at(day, 0), at(day, 23.99), HOME, visit=False, every_min=20)
    story.stay(at(3, 0), at(3, 8), HOME, visit=False, every_min=20)
    # A half-hour walk (2.4 km, 1.3 m/s), then the drive.
    story.move(at(3, 8), at(3, 8.5), HOME, offset(HOME, 2400, 0), activity=None, every_min=1)
    story.move(
        at(3, 8.5), at(3, 11), offset(HOME, 2400, 0), KANSAS_CITY, activity=None, every_min=1
    )
    story.stay(at(3, 11), at(4, 9), KANSAS_CITY, visit=False, every_min=20)
    story.move(at(4, 9), at(4, 12), KANSAS_CITY, HOME, activity=None, every_min=1)
    story.stay(at(4, 12), at(4, 23.99), HOME, visit=False, every_min=20)
    story.save()
    run(user)
    (trip,) = trips(user)
    legs = legs_of(user, trip)
    assert [g.mode for g in legs] == ["walk", "drive", "drive"]
    assert legs[0].source_segments == []
    (hotel,) = stops_of(user, trip)
    assert hotel.kind == "lodging" and hotel.source_segment_id is None
    assert detection_of(user, trip).evidence["legs_from_points"] == 3


def test_mode_blips_shorter_than_the_minimum_are_absorbed():
    pts = []
    t = 0.0
    lon = 0.0
    for k in range(60):  # an hour driving at ~25 m/s, with a one-minute crawl in the middle
        step = 1_500 if k != 30 else 60
        lon += step / 111_320.0
        t += 60
        pts.append((t, lon, 0.0))
    assert [r[2] for r in detection.speed_runs(pts, 180)] == ["drive"]


def test_a_jump_of_more_than_100_km_is_a_flight():
    pts = [(0.0, 0.0, 0.0), (60.0, 0.01, 0.0), (7_200.0, 15.0, 0.0), (7_260.0, 15.01, 0.0)]
    assert "flight" in [r[2] for r in detection.speed_runs(pts, 0)]


# --- Home moves ---------------------------------------------------------------------------------


def test_a_trip_across_a_home_move_ends_at_the_new_home(user):
    confirmed_home(user, valid_to=dt.date(2025, 3, 9))
    confirmed_home(user, where=NEW_HOME, valid_from=dt.date(2025, 3, 10))
    story = Story(user)
    home_days(story, 1, 6)
    story.stay(at(7, 0), at(7, 8), HOME, place_id="home-synthetic")
    story.move(at(7, 8), at(7, 17), HOME, DENVER)
    story.stay(at(7, 17), at(10, 8), DENVER, place_id="hotel")
    story.move(at(10, 8), at(10, 18), DENVER, NEW_HOME)
    story.stay(at(10, 18), at(10, 23.99), NEW_HOME, place_id="new-home")
    home_days(story, 11, 13, where=NEW_HOME)
    story.save()
    run(user)
    (trip,) = trips(user)
    det = detection_of(user, trip)
    assert det.evidence["nights_away"] == 3 and det.evidence["home_changed"]
    assert (trip.start_date, trip.end_date) == (dt.date(2025, 3, 7), dt.date(2025, 3, 10))
    assert legs_of(user, trip)[-1].end_utc == at(10, 18)


# --- Flights ------------------------------------------------------------------------------------


def flight_story(user, *, flying=True):
    """Drive to MCI, fly to DEN, two nights in Denver, fly back, drive home."""
    confirmed_home(user)
    story = Story(user)
    home_days(story, 1, 2)
    story.stay(at(3, 0), at(3, 6), HOME, place_id="home-synthetic")
    story.move(at(3, 6), at(3, 9), HOME, MCI)
    story.stay(at(3, 9), at(3, 10), MCI, place_id="mci")
    if flying:
        story.move(at(3, 10), at(3, 11.5), MCI, DEN, activity="FLYING", every_min=0)
    story.move(at(3, 12), at(3, 12.75), DEN, DENVER)
    story.stay(at(3, 12.75), at(5, 8), DENVER, place_id="hotel")
    story.move(at(5, 8), at(5, 8.75), DENVER, DEN)
    story.stay(at(5, 8.75), at(5, 10), DEN, place_id="den")
    if flying:
        story.move(at(5, 10), at(5, 12.5), DEN, MCI, activity="FLYING", every_min=0)
    story.move(at(5, 13), at(5, 16), MCI, HOME)
    story.stay(at(5, 16), at(5, 23.99), HOME, place_id="home-synthetic")
    home_days(story, 6, 7)
    return story.save()


_ROW = iter(range(1, 10_000))


def record(user, origin, destination, date, dep, arr, number):
    n = next(_ROW)
    with rls_context(user.pk):
        return FlightRecord.objects.create(
            owner=user,
            row_key=f"det-row-{n}",
            content_hash=f"h{n}",
            row_number=n,
            status=FlightRecord.Status.RESOLVED,
            date=date,
            date_precision="day",
            dep_time=dep,
            arr_time=arr,
            from_code=origin,
            to_code=destination,
            origin_airport=Airport.objects.get(iata_code=origin),
            destination_airport=Airport.objects.get(iata_code=destination),
            flight_number=number,
        )


def two_records(user):
    return (
        record(user, "MCI", "DEN", dt.date(2025, 3, 3), dt.time(10), dt.time(10, 30), "XX100"),
        record(user, "DEN", "MCI", dt.date(2025, 3, 5), dt.time(9), dt.time(12, 30), "XX101"),
    )


FLIGHT_MODES = ["drive", "flight", "drive", "drive", "flight", "drive"]


def test_flying_legs_are_matched_to_flight_records(user):
    load_reference()
    flight_story(user)
    out, back = two_records(user)
    summary = run(user)
    assert summary["flights_matched"] == 2, summary
    (trip,) = trips(user)
    legs = legs_of(user, trip)
    assert [g.mode for g in legs] == FLIGHT_MODES
    flights = [g for g in legs if g.mode == "flight"]
    with rls_context(user.pk):
        assert [g.flight_number for g in flights] == ["XX100", "XX101"]
        assert {FlightLink.objects.get(leg=g).record_id for g in flights} == {out.pk, back.pk}
        assert {FlightLink.objects.get(leg=g).how for g in flights} == {"detected"}
        assert all(Route.objects.get(pk=g.current_route_id).kind == "great_circle" for g in flights)
        # Matched records aren't grouped into a flight candidate of their own.
        assert grouping.group_flights(user)["candidates_created"] == 0
    assert len(trips(user)) == 1
    assert run(user)["unchanged"] == 1


def test_a_flight_candidate_is_absorbed_into_the_detected_trip(user):
    load_reference()
    two_records(user)
    with rls_context(user.pk):
        grouping.group_flights(user)
    (flight_candidate,) = trips(user, source="flight_import")
    flight_story(user)
    with rls_context(user.pk):
        assert dedupe.link_flying_segments(user.pk) == 2
    summary = run(user)
    assert summary["flight_legs_absorbed"] == 2 and summary["flight_candidates_removed"] == 1
    (trip,) = trips(user)
    assert trip.source == "detected"
    assert [g.mode for g in legs_of(user, trip)] == FLIGHT_MODES
    with rls_context(user.pk):
        links = list(FlightLink.objects.filter(owner=user).select_related("leg"))
        assert {link.leg.trip_id for link in links} == {trip.pk}
        assert all(link.leg.source_segments for link in links)  # the FLYING segments
        assert not Trip.objects.filter(pk=flight_candidate.pk).exists()
    assert run(user)["unchanged"] == 1


def test_flights_imported_after_detection_fill_in_the_detected_legs(user):
    load_reference()
    flight_story(user)
    run(user)
    (trip,) = trips(user)
    flights = [g for g in legs_of(user, trip) if g.mode == "flight"]
    assert all(g.origin_airport_id and g.destination_airport_id for g in flights)
    two_records(user)
    with rls_context(user.pk):
        result = grouping.group_flights(user)
    assert result["matched"] == 2 and result["candidates_created"] == 0
    flights = [g for g in legs_of(user, trip) if g.mode == "flight"]
    assert [g.flight_number for g in flights] == ["XX100", "XX101"]


# --- Reviews and integrity ----------------------------------------------------------------------


def test_a_rejected_candidate_never_resurfaces(user):
    week_with_trip(user)
    run(user)
    (trip,) = trips(user)
    with rls_context(user.pk):
        candidates.reject(user, trip)
        assert RejectedCandidate.objects.filter(fingerprint=trip.detection_fingerprint).exists()
    summary = run(user)
    assert summary["skipped_rejected"] == 1 and summary["created"] == 0
    assert trips(user) == []


def test_confirming_locks_and_new_history_only_flags_the_trip(user):
    week_with_trip(user)
    run(user)
    (trip,) = trips(user)
    with rls_context(user.pk):
        candidates.confirm(Trip.objects.get(pk=trip.pk))
    (trip,) = trips(user)
    assert trip.status == "confirmed" and trip.locked and trip.visibility == "participants"
    before = (
        [(g.pk, g.current_route_id, g.end_utc) for g in legs_of(user, trip)],
        [(s.pk, s.depart_utc) for s in stops_of(user, trip)],
    )
    # New points inside the trip (a tracker app's, say): its source changed.
    Story(user).stay(
        at(3, 16.1), at(3, 20), offset(KANSAS_CITY, 2000, 0), visit=False, every_min=10
    ).save()
    summary = run(user, dt.date(2025, 3, 3), dt.date(2025, 3, 3))
    assert summary["flagged"] == 1 and summary["created"] == 0, summary
    (after,) = trips(user)
    assert after.needs_review and after.locked and after.status == "confirmed"
    with rls_context(user.pk):
        flag = ReviewFlag.objects.get(trip=after)
    assert flag.reason == "source_changed" and flag.resolved_at is None
    assert (
        [(g.pk, g.current_route_id, g.end_utc) for g in legs_of(user, after)],
        [(s.pk, s.depart_utc) for s in stops_of(user, after)],
    ) == before
    assert run(user)["flagged"] == 0  # one change, one flag


def typed_trip(user, *, timed_leg=False):
    with rls_context(user.pk):
        typed = services.create_trip(
            user,
            {"title": "Typed", "start_date": dt.date(2025, 3, 4), "end_date": dt.date(2025, 3, 4)},
        )
        if timed_leg:
            Leg.objects.create(
                trip=typed,
                sequence=1,
                mode="drive",
                author=user,
                start_utc=at(4, 9),
                end_utc=at(4, 12),
                time_precision="exact",
            )
    return typed


def test_detections_overlapping_a_trip_with_timed_legs_are_dropped(user):
    week_with_trip(user)
    typed = typed_trip(user, timed_leg=True)
    summary = run(user)
    assert summary["skipped_overlap"] == 1 and summary["created"] == 0
    assert [t.pk for t in trips(user)] == [typed.pk]


def test_a_detection_overlapping_a_typed_trip_is_offered_to_it(user):
    """D-250: a hand-typed trip without timed legs gets the detection as a suggestion (a
    candidate that says so), never applied to it by itself (rule 7)."""
    week_with_trip(user)
    typed = typed_trip(user)
    summary = run(user)
    assert summary["suggested"] == 1 and summary["created"] == 1, summary
    candidate = trips(user, status="candidate")[0]
    assert detection_of(user, candidate).evidence["suggested_for"] == [typed.pk]
    assert legs_of(user, typed) == [] and stops_of(user, typed) == []
    assert run(user)["unchanged"] == 1  # stable across runs
    with rls_context(user.pk):
        target = candidates.attach(
            user, Trip.objects.get(pk=candidate.pk), Trip.objects.get(pk=typed.pk)
        )
    assert [g.mode for g in legs_of(user, target)] == ["drive", "walk", "drive"]
    assert [s.kind for s in stops_of(user, target)] == ["visit", "lodging"]
    assert (target.start_date, target.end_date) == (dt.date(2025, 3, 3), dt.date(2025, 3, 4))
    assert target.edited_in_app_at is not None and target.status == "confirmed"
    assert trips(user, status="candidate") == []
    # Not offered again: the guess is remembered as rejected (and the trip now has timed legs).
    summary = run(user)
    assert summary["created"] == 0 and summary["suggested"] == 0
    assert len(legs_of(user, target)) == 3


def test_a_detection_overlapping_a_detected_trip_is_not_a_suggestion(user):
    week_with_trip(user)
    run(user)
    (trip,) = trips(user)
    with rls_context(user.pk):
        candidates.confirm(Trip.objects.get(pk=trip.pk))
        Leg.objects.filter(trip=trip).update(time_precision="day")
    summary = run(user)
    assert summary["suggested"] == 0 and summary["created"] == 0


def test_a_suggestion_can_only_go_to_its_trip(user):
    from travel.trips.services import TripError

    week_with_trip(user)
    typed = typed_trip(user)
    with rls_context(user.pk):
        other = services.create_trip(
            user,
            {"title": "Other", "start_date": dt.date(2025, 5, 1), "end_date": dt.date(2025, 5, 1)},
        )
    run(user)
    candidate = trips(user, status="candidate")[0]
    with rls_context(user.pk), pytest.raises(TripError):
        candidates.attach(user, Trip.objects.get(pk=candidate.pk), Trip.objects.get(pk=other.pk))
    assert typed.pk != other.pk


# --- Unused places (D-250) -------------------------------------------------------------------------


def places_of(user):
    from travel.trips.models import Place

    with as_owner():
        return {p.pk: p for p in Place.objects.filter(owner=user)}


def test_rejecting_drops_the_places_detection_made_for_it_only(user):
    from django.contrib.gis.geos import Point

    from travel.trips.models import Place

    week_with_trip(user)
    run(user)
    made = places_of(user)
    assert made and all(p.made_by_detection for p in made.values())
    (trip,) = trips(user)
    with rls_context(user.pk):
        # The user's own unnamed place (source `geocoded`, like detection's) and a detection
        # place the user reused on a trip of their own.
        mine = Place.objects.create(
            owner=user, point=Point(*offset(KANSAS_CITY, 900, 0), srid=4326), source="geocoded"
        )
        reused_id = stops_of(user, trip)[0].place_id
        own = services.create_trip(
            user,
            {"title": "Mine", "start_date": dt.date(2025, 6, 1), "end_date": dt.date(2025, 6, 1)},
        )
        Stop.objects.create(trip=own, place_id=reused_id, kind="visit", author=user)
        candidates.reject(user, Trip.objects.get(pk=trip.pk))
    left = places_of(user)
    assert mine.pk in left and reused_id in left
    assert set(left) == {mine.pk, reused_id}


def test_a_run_drops_places_left_by_removed_candidates(user):
    week_with_trip(user)
    run(user)
    assert places_of(user)
    with as_owner():
        TimelineSegment.objects.filter(owner=user).update(is_current=False)
        LocationPoint.objects.filter(owner=user, ts__gte=at(3, 9), ts__lte=at(4, 11)).delete()
    summary = run(user)
    assert summary["removed"] == 1 and summary["places_removed"] >= 1
    assert all(not p.made_by_detection for p in places_of(user).values())


# --- Settings validation (D-250) -----------------------------------------------------------------


def test_settings_validation_is_strict():
    ok, errors = detection.validate_settings({"home_radius_m": 1200, "night_end": "06:00"})
    assert errors == {} and ok.home_radius_m == 1200 and ok.night_end == dt.time(6)
    assert ok.night_start == dt.time(1)  # the other bound keeps its default
    _, errors = detection.validate_settings(
        {
            "home_radius_m": 50,
            "day_trip_min_km": "far",
            "stay_min_minutes": True,
            "min_mode_minutes": float("nan"),
            "night_start": "1:00",
            "colour": "red",
        }
    )
    assert set(errors) == {
        "home_radius_m",
        "day_trip_min_km",
        "stay_min_minutes",
        "min_mode_minutes",
        "night_start",
        "colour",
    }
    assert "between 100 and 10000" in errors["home_radius_m"]
    _, errors = detection.validate_settings({"night_start": "05:00", "night_end": "01:00"})
    assert set(errors) == {"night_end"}
    _, errors = detection.validate_settings({"night_start": "06:00"})  # after the default end
    assert set(errors) == {"night_end"}
    for name, (lo, hi) in detection.BOUNDS.items():
        assert detection.validate_settings({name: lo})[1] == {}
        assert detection.validate_settings({name: hi})[1] == {}


def test_an_edited_candidate_is_never_rebuilt_or_removed(user):
    week_with_trip(user)
    run(user)
    (trip,) = trips(user)
    with rls_context(user.pk):
        services.update_trip(user, Trip.objects.get(pk=trip.pk), {"title": "Mine now"})
    with as_owner():
        TimelineSegment.objects.filter(owner=user).update(is_current=False)
    summary = run(user)
    assert summary["removed"] == 0 and summary["created"] == 0
    (kept,) = trips(user)
    assert kept.pk == trip.pk and kept.title == "Mine now" and len(legs_of(user, kept)) == 3
    assert kept.needs_review  # its history changed under it


def test_a_candidate_nothing_detects_any_more_is_removed(user):
    week_with_trip(user)
    run(user)
    with as_owner():
        # (Only possible by hand: raw history is append-only and re-imports never delete.)
        TimelineSegment.objects.filter(owner=user).update(is_current=False)
        LocationPoint.objects.filter(owner=user, ts__gte=at(3, 9), ts__lte=at(4, 11)).delete()
    assert run(user)["removed"] == 1
    assert trips(user) == []


def test_a_range_run_touches_only_its_range(user):
    confirmed_home(user)
    story = Story(user)
    home_days(story, 1, 2)
    overnight_trip(story, 3)
    home_days(story, 5, 12)
    overnight_trip(story, 13)
    home_days(story, 15, 16)
    story.save()
    run(user)
    first, second = trips(user)
    with as_owner():
        TripDetection.objects.filter(trip__in=[first, second]).update(content_hash="stale")
    summary = run(user, dt.date(2025, 3, 13), dt.date(2025, 3, 14))
    assert summary["rebuilt"] == 1 and summary["unchanged"] == 0
    assert detection_of(user, first).content_hash == "stale"
    assert detection_of(user, second).content_hash != "stale"


def test_detection_cannot_change_a_confirmed_trip_even_by_mistake(user):
    week_with_trip(user)
    run(user)
    (trip,) = trips(user)
    with rls_context(user.pk):
        candidates.confirm(Trip.objects.get(pk=trip.pk))
    leg = legs_of(user, trip)[0]
    statements = [
        ("UPDATE trips_trip SET title = 'x' WHERE id = %s", trip.pk),
        ("DELETE FROM trips_trip WHERE id = %s", trip.pk),
        ("UPDATE trips_leg SET mode = 'walk' WHERE id = %s", leg.pk),
        ("DELETE FROM trips_stop WHERE trip_id = %s", trip.pk),
        ("DELETE FROM trips_tripparticipant WHERE trip_id = %s", trip.pk),
        ("DELETE FROM trips_route WHERE leg_id = %s", leg.pk),
    ]
    for sql, arg in statements:
        with (
            rls_context(user.pk, ctx="detection"),
            pytest.raises(Exception, match="trip detection never changes"),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(sql, [arg])
    with rls_context(user.pk, ctx="detection"), connection.cursor() as cursor:
        # Flagging is the one write allowed.
        cursor.execute("UPDATE trips_trip SET needs_review = true WHERE id = %s", [trip.pk])
        assert cursor.rowcount == 1
    with rls_context(user.pk), connection.cursor() as cursor:
        # The owner's own edits are unaffected.
        cursor.execute("UPDATE trips_trip SET title = 'Renamed' WHERE id = %s", [trip.pk])
        assert cursor.rowcount == 1


def test_detection_makes_only_unreviewed_candidates(user):
    with (
        rls_context(user.pk, ctx="detection"),
        pytest.raises(Exception, match="not allowed"),
    ):
        # A trip as the app makes one: confirmed and edited in the app.
        services.create_trip(
            user,
            {"title": "x", "start_date": dt.date(2025, 3, 1), "end_date": dt.date(2025, 3, 1)},
        )


# --- Split and merge with stops ------------------------------------------------------------------


def test_split_and_merge_a_detected_candidate(user):
    week_with_trip(user)
    run(user)
    (trip,) = trips(user)
    original = trip.detection_fingerprint
    legs = legs_of(user, trip)
    with rls_context(user.pk):
        first, second = candidates.split(user, trip, legs[1].pk, title="Way home")
    assert [g.mode for g in legs_of(user, first)] == ["drive", "walk"]
    assert [g.mode for g in legs_of(user, second)] == ["drive"]
    # The hotel ends the first part and starts the second: it is in both.
    assert [s.kind for s in stops_of(user, first)] == ["visit", "lodging"]
    assert [s.kind for s in stops_of(user, second)] == ["lodging"]
    assert legs_of(user, second)[0].origin_stop_id == stops_of(user, second)[0].pk
    with rls_context(user.pk):
        assert RejectedCandidate.objects.filter(fingerprint=original).exists()
        assert TripDetection.objects.filter(trip__in=[first, second]).count() == 2
    # Both parts are the owner's decision now: detection leaves them be.
    summary = run(user)
    assert summary["skipped_overlap"] + summary["skipped_rejected"] == 1
    assert {t.pk for t in trips(user)} == {first.pk, second.pk}
    with rls_context(user.pk):
        merged = candidates.merge(
            user, Trip.objects.get(pk=second.pk), Trip.objects.get(pk=first.pk)
        )
    assert merged.pk == first.pk
    assert [g.mode for g in legs_of(user, merged)] == ["drive", "walk", "drive"]
    assert len(stops_of(user, merged)) == 3
    assert [t.pk for t in trips(user)] == [first.pk]


def test_a_confirmed_detected_trip_counts_in_territory_stats(user):
    from tests.territory_data import make_world
    from travel.stats.models import TerritoryVisit
    from travel.stats.territories import refresh_owner

    make_world()
    week_with_trip(user)
    run(user)
    (trip,) = trips(user)
    with rls_context(user.pk):
        refresh_owner(user.pk)
        assert not TerritoryVisit.objects.filter(trip=trip).exists()  # candidates don't count
        candidates.confirm(Trip.objects.get(pk=trip.pk))
        refresh_owner(user.pk)
        assert TerritoryVisit.objects.filter(trip=trip, person_id=user.person_id).exists()


# --- Through the Timeline importer: rules 6 and 7 end to end ------------------------------------


@pytest.fixture
def bulk(settings, tmp_path):
    settings.BULK_DIR = tmp_path / "bulk"
    return settings.BULK_DIR


def run_import(user, document, tmp_path) -> ImportBatch:
    data = synth.dumps(document)
    path = tmp_path / f"upload-{len(data)}-{hash(data)}.json"
    path.write_bytes(data)
    with rls_context(user.pk):
        raw = rawstore.find_existing(user.pk, rawstore.sha256_file(path))
        raw = raw or rawstore.store_file(user.pk, path, original_name="Timeline.json")
        batch = ImportBatch.objects.create(owner=user, kind="google_timeline", raw_file=raw)
    return importers.run(batch.pk, user.pk)


def road_trip_with_homes():
    """synth.road_trip() (home in Wichita, a night in Kansas City) with the day before at
    home."""
    doc = synth.road_trip()
    doc["semanticSegments"].insert(
        0,
        synth.visit(
            synth.t(1, 0) - dt.timedelta(days=1), synth.t(1, 0), synth.WICHITA, "ChIJsyntheticHome"
        ),
    )
    return doc


def hotel_index(doc) -> int:
    return next(
        k
        for k, s in enumerate(doc["semanticSegments"])
        if s.get("visit", {}).get("topCandidate", {}).get("placeId") == "ChIJsyntheticHotel"
    )


def test_reimports_never_delete_and_only_flag_a_confirmed_trip(user, bulk, tmp_path):
    lat, lon = synth.WICHITA
    confirmed_home(user, where=(lon, lat), valid_from=dt.date(2025, 1, 1))
    run_import(user, road_trip_with_homes(), tmp_path)
    run(user)
    (trip,) = trips(user)
    with as_owner():
        points = LocationPoint.objects.filter(owner=user).count()
        segments = TimelineSegment.objects.filter(owner=user, is_current=True).count()
    # An export that lost the raw points and the first drive: nothing is deleted, the
    # candidate stays as it was.
    smaller = road_trip_with_homes()
    smaller["rawSignals"] = smaller["rawSignals"][-1:]
    del smaller["semanticSegments"][2]
    run_import(user, smaller, tmp_path)
    assert run(user)["unchanged"] == 1
    with as_owner():
        assert LocationPoint.objects.filter(owner=user).count() == points
        assert TimelineSegment.objects.filter(owner=user, is_current=True).count() == segments
    (same,) = trips(user)
    assert same.pk == trip.pk
    # Confirmed, then the hotel visit changes in a re-import: flagged, never changed.
    with rls_context(user.pk):
        candidates.confirm(Trip.objects.get(pk=trip.pk))
    before = [(g.pk, g.source_segments) for g in legs_of(user, trip)]
    stops_before = [(s.pk, s.source_segment_id) for s in stops_of(user, trip)]
    edited = road_trip_with_homes()
    edited["semanticSegments"][hotel_index(edited)]["visit"]["topCandidate"]["placeId"] = (
        "ChIJsyntheticOtherHotel"
    )
    batch = run_import(user, edited, tmp_path)
    assert batch.summary["trips_flagged_for_review"] == 1
    run(user)
    (after,) = trips(user)
    assert after.needs_review and after.status == "confirmed" and after.locked
    with rls_context(user.pk):
        assert ReviewFlag.objects.filter(trip=after, resolved_at__isnull=True).count() == 1
    assert [(g.pk, g.source_segments) for g in legs_of(user, after)] == before
    assert [(s.pk, s.source_segment_id) for s in stops_of(user, after)] == stops_before


# --- Runs: the job and the queued runs ----------------------------------------------------------


def _queued(name):
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT args FROM procrastinate_jobs WHERE task_name = %s ORDER BY id", [name]
        )
        return [json.loads(a) if isinstance(a, str) else a for (a,) in cursor.fetchall()]


def test_an_import_queues_detection_over_the_days_it_added(user, bulk, tmp_path):
    run_import(user, road_trip_with_homes(), tmp_path)
    (args,) = _queued("history.detect_trips")
    assert args["owner_id"] == user.pk
    assert (args["first"], args["last"]) == ("2025-02-28", "2025-03-03")
    run_import(user, road_trip_with_homes(), tmp_path)  # identical: nothing new to detect
    assert len(_queued("history.detect_trips")) == 1


def test_a_confirmed_home_change_queues_detection_over_its_days(client, user):
    with as_owner():
        client.force_login(user)
    response = client.post(
        "/api/v1/home-periods",
        {"lon": HOME[0], "lat": HOME[1], "valid_from": "2024-01-01", "valid_to": "2024-06-30"},
        content_type="application/json",
    )
    assert response.status_code == 201
    (args,) = _queued("history.detect_trips")
    assert (args["first"], args["last"]) == ("2024-01-01", "2024-07-01")
    period = response.json()["id"]
    client.patch(
        f"/api/v1/home-periods/{period}", {"valid_to": None}, content_type="application/json"
    )
    assert _queued("history.detect_trips")[-1] == {
        "owner_id": user.pk,
        "first": "2024-01-01",
        "last": None,
    }


@pytest.mark.django_db(transaction=True)
def test_the_nightly_job_runs_detection_for_each_member():
    from travel.core import jobs

    with as_owner():
        user = user_with_person(display_name="Synthetic nightly")
    week_with_trip(user)
    summary = jobs.run_job("trip_detection")
    assert summary.failed == 0 and summary.succeeded >= 1
    assert len(trips(user)) == 1


def test_e2e_cleanup_forgets_rejections_only_inside_the_fixture(user, bulk, tmp_path):
    """`./dev e2e` rejects a candidate from its SYNTHETIC trips fixture (item 19); the cleanup
    forgets that rejection so the next run sees the candidate again, and nothing else."""
    import io

    from django.core.management import call_command
    from django.db.backends.postgresql.psycopg_any import DateTimeTZRange

    lat, lon = synth.WICHITA
    confirmed_home(user, where=(lon, lat), valid_from=dt.date(2025, 1, 1))
    batch = run_import(user, road_trip_with_homes(), tmp_path)
    run(user)
    (trip,) = trips(user)
    with rls_context(user.pk):
        candidates.reject(user, trip)
    with as_owner():
        other = user_with_person(display_name="Synthetic other")
        far = DateTimeTZRange(
            dt.datetime(2001, 1, 1, tzinfo=dt.UTC), dt.datetime(2001, 1, 2, tzinfo=dt.UTC)
        )
        RejectedCandidate.objects.create(owner=user, fingerprint="outside", time_range=far)
        inside = RejectedCandidate.objects.get(owner=user, fingerprint=trip.detection_fingerprint)
        RejectedCandidate.objects.create(
            owner=other, fingerprint="someone else", time_range=inside.time_range
        )
        sha = ImportBatch.objects.select_related("raw_file").get(pk=batch.pk).raw_file.sha256
    with as_owner():
        call_command("e2e_cleanup", sha, stdout=io.StringIO())
        left = set(RejectedCandidate.objects.values_list("fingerprint", flat=True))
    assert left == {"outside", "someone else"}
    assert run(user)["created"] == 1
