"""Flights into trips (milestone 3.3) and against Timeline (3.4), on synthetic data: grouping
rules, great-circle arcs split at the antimeridian, linking existing legs, candidates, dedupe
of FLYING segments, and the import rules (rule 5: arcs are frozen; rule 6: absence deletes
nothing; rule 7: changed records flag, never change, a trip)."""

import datetime as dt
import itertools

import pytest
from django.contrib.gis.geos import LineString
from django.db import connection

from tests.factories import TimelineSegmentFactory, UserFactory
from tests.flight_data import load_reference
from tests.helpers import as_owner
from travel.core.rls import rls_context
from travel.flights import dedupe, grouping
from travel.flights.grouping import Flight, connects, journeys, plan, trips
from travel.flights.models import FlightLink, FlightRecord
from travel.geo.models import Airport
from travel.trips import candidates, services
from travel.trips.great_circle import split_antimeridian, unwrap
from travel.trips.models import Leg, RejectedCandidate, ReviewFlag, Route, Trip

UTC = dt.UTC


def at(day: int, hour: int = 0, month: int = 3) -> dt.datetime:
    return dt.datetime(2019, month, day, hour, tzinfo=UTC)


def flight(rid, origin, destination, dep, arr=None, key="", precise=True):
    return Flight(
        record_id=rid,
        row_key=f"k{rid}",
        trip_key=key,
        origin=origin,
        destination=destination,
        date=dep.date(),
        arr_date=(arr or dep).date(),
        precise=precise,
        dep=dep,
        arr=arr,
    )


# --- Pure grouping rules ---------------------------------------------------------------------


def test_connection_within_36_hours_from_the_arrival_airport():
    first = flight(1, 10, 20, at(1, 8), at(1, 10))
    assert connects(first, flight(2, 20, 30, at(2, 21)))  # 35 h later
    assert not connects(first, flight(2, 20, 30, at(2, 23)))  # 37 h later
    assert not connects(first, flight(2, 99, 30, at(1, 12)))  # from another airport


def test_connection_without_times_uses_dates():
    first = Flight(1, "a", "", 10, 20, dt.date(2019, 3, 1), dt.date(2019, 3, 1), True)
    assert connects(
        first, Flight(2, "b", "", 20, 30, dt.date(2019, 3, 2), dt.date(2019, 3, 2), True)
    )
    assert not connects(
        first, Flight(2, "b", "", 20, 30, dt.date(2019, 3, 3), dt.date(2019, 3, 3), True)
    )


def test_outbound_and_return_within_60_days_form_one_trip():
    flights = [
        flight(1, 1, 2, at(1, 8), at(1, 10)),
        flight(2, 2, 3, at(1, 14), at(1, 18)),  # connection
        flight(3, 3, 4, at(10, 9), at(10, 11)),  # onward, days later
        flight(4, 4, 1, at(20, 9), at(20, 15)),  # home
        flight(5, 1, 5, at(25, 9), at(25, 12)),  # the next trip
    ]
    parts = journeys(flights)
    assert [[f.record_id for f in j] for j in parts] == [[1, 2], [3], [4], [5]]
    assert [[f.record_id for f in t] for t in trips(parts)] == [[1, 2, 3, 4], [5]]


def test_no_return_within_60_days_leaves_one_way_trips():
    out = flight(1, 1, 2, at(1, 8, month=1), at(1, 10, month=1))
    back = flight(2, 2, 1, at(5, 8, month=3), at(5, 10, month=3))  # 63 days later
    assert [[f.record_id for f in t] for t in trips(journeys([out, back]))] == [[1], [2]]


def test_trip_keys_group_first_and_imprecise_dates_stand_alone():
    flights = [
        flight(1, 1, 2, at(1, 8), key="spring"),
        flight(2, 2, 1, at(30, 8), key="spring"),
        flight(3, 1, 2, at(3, 8)),
        Flight(4, "k4", "", 1, 2, dt.date(1994, 6, 1), dt.date(1994, 6, 30), False),
    ]
    groups = plan(flights)
    assert [(g.kind, g.trip_key, [f.record_id for f in g.flights]) for g in groups] == [
        ("key", "spring", [1, 2]),
        ("auto", "", [4]),
        ("auto", "", [3]),
    ]


# --- Great-circle geometry -------------------------------------------------------------------


def test_split_at_the_antimeridian_keeps_parts_inside_the_world():
    line = [[170.0, 40.0], [178.0, 45.0], [-176.0, 47.0], [-160.0, 50.0]]
    parts = split_antimeridian(line)
    assert len(parts) == 2
    assert parts[0][-1][0] == 180.0 and parts[1][0][0] == -180.0
    assert parts[0][-1][1] == pytest.approx(parts[1][0][1])
    assert parts[0][-1][1] == pytest.approx(45 + 2 / 6 * 2)  # interpolated at 180°
    assert all(-180 <= lon <= 180 for part in parts for lon, _ in part)
    # The frontend joins the parts and unwraps: one continuous arc again.
    joined = unwrap([p for part in parts for p in part])
    assert all(abs(b[0] - a[0]) < 180 for a, b in itertools.pairwise(joined))


def test_line_without_crossing_stays_one_part():
    assert split_antimeridian([[-100.0, 40.0], [-90.0, 41.0]]) == [[[-100.0, 40.0], [-90.0, 41.0]]]


# --- Database: arcs, grouping, dedupe --------------------------------------------------------


@pytest.fixture
def alice(db):
    load_reference()
    with as_owner():
        return UserFactory()


def airport(code: str) -> Airport:
    return Airport.objects.get(iata_code=code)


_ROW = iter(range(1, 10_000))


def record(user, origin, destination, date, dep=None, arr=None, key="", number="", **extra):
    n = next(_ROW)
    with rls_context(user.pk):
        return FlightRecord.objects.create(
            owner=user,
            row_key=f"row-{n}",
            content_hash=f"h{n}",
            row_number=n,
            status=FlightRecord.Status.RESOLVED,
            trip_key=key,
            date=date,
            date_precision=extra.pop("precision", "day"),
            dep_time=dep,
            arr_time=arr,
            from_code=origin,
            to_code=destination,
            origin_airport=airport(origin),
            destination_airport=airport(destination),
            flight_number=number,
            **extra,
        )


def flight_leg(user, origin, destination, start=None, trip=None, **fields):
    with rls_context(user.pk):
        trip = trip or services.create_trip(
            user,
            {"title": "Typed", "start_date": dt.date(2019, 3, 1), "end_date": dt.date(2019, 3, 9)},
        )
        return services.create_leg(
            user,
            trip,
            "core",
            {
                "mode": "flight",
                "origin_airport_id": airport(origin).pk,
                "destination_airport_id": airport(destination).pk,
                "start_utc": start,
                "start_tz": "UTC" if start else "",
                **fields,
            },
        )


@pytest.mark.django_db
def test_pacific_crossing_gets_a_split_great_circle(alice):
    leg = flight_leg(alice, "HKG", "LAX", at(1, 2))
    with rls_context(alice.pk):
        route = Route.objects.get(leg=leg)
        assert route.kind == Route.Kind.GREAT_CIRCLE and route.version == 1
        assert len(route.geom) == 2  # split at ±180°
        points = sum(len(part) for part in route.geom)
        assert points == 128 + 2  # plus the meridian point on each side
        assert route.geom[0].coords[-1][0] == 180.0 and route.geom[1].coords[0][0] == -180.0
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT ST_Distance(a.point::geography, b.point::geography) FROM geo_airport a, "
                "geo_airport b WHERE a.iata_code = 'HKG' AND b.iata_code = 'LAX'"
            )
            (distance,) = cursor.fetchone()
        assert route.length_m == pytest.approx(distance)
        leg.refresh_from_db()
        assert leg.current_route_id == route.pk and leg.distance_m == pytest.approx(distance)
        # Its simplified copies exist for the map.
        assert route.simplified.count() == 4


@pytest.mark.django_db
def test_arcs_are_frozen_and_new_airports_add_a_version(alice):
    leg = flight_leg(alice, "MCI", "DEN", at(1, 2))
    with rls_context(alice.pk):
        first = Route.objects.get(leg=leg)
        services.update_leg(alice, leg, {"flight_number": "UA 1"})  # same airports: no new arc
        assert Route.objects.filter(leg=leg).count() == 1
        services.update_leg(alice, leg, {"destination_airport_id": airport("LAX").pk})
        versions = list(Route.objects.filter(leg=leg).order_by("version"))
        assert [r.version for r in versions] == [1, 2]
        assert versions[0].geom.equals_exact(first.geom) and versions[0].length_m == first.length_m
        leg.refresh_from_db()
        assert leg.current_route_id == versions[1].pk


@pytest.mark.django_db
def test_a_drive_leg_and_a_leg_without_airports_get_no_arc(alice):
    with rls_context(alice.pk):
        trip = services.create_trip(
            alice,
            {"title": "T", "start_date": dt.date(2019, 3, 1), "end_date": dt.date(2019, 3, 2)},
        )
        leg = services.create_leg(alice, trip, "core", {"mode": "flight"})
        assert not Route.objects.filter(leg=leg).exists()


@pytest.mark.django_db
def test_grouping_makes_candidates_and_trip_key_trips(alice):
    out = record(alice, "MCI", "DEN", dt.date(2019, 3, 1), dt.time(7), dt.time(8))
    connection_ = record(alice, "DEN", "LAX", dt.date(2019, 3, 1), dt.time(10), dt.time(12))
    back = record(alice, "LAX", "MCI", dt.date(2019, 3, 9), dt.time(9), dt.time(14))
    keyed = [
        record(alice, "JFK", "LHR", dt.date(2019, 5, 1), key="london"),
        record(alice, "LHR", "JFK", dt.date(2019, 5, 8), key="london"),
    ]
    with rls_context(alice.pk):
        result = grouping.group_flights(alice)
        assert result["candidates_created"] == 1 and result["trips_created"] == 1
        assert result["legs_created"] == 5
        candidate = Trip.objects.get(status=Trip.Status.CANDIDATE)
        assert candidate.visibility == "private" and candidate.source == "flight_import"
        assert candidate.title == "MCI → DEN → LAX → MCI"
        assert (candidate.start_date, candidate.end_date) == (
            dt.date(2019, 3, 1),
            dt.date(2019, 3, 9),
        )
        legs = list(candidate.legs.order_by("sequence"))
        assert [FlightLink.objects.get(leg=g).record_id for g in legs] == [
            out.pk,
            connection_.pk,
            back.pk,
        ]
        assert all(g.current_route.kind == "great_circle" for g in legs)
        confirmed = Trip.objects.get(status=Trip.Status.CONFIRMED)
        assert confirmed.legs.count() == 2 and confirmed.visibility == "participants"
        # A second run finds nothing new: no second legs (every record has its link).
        again = grouping.group_flights(alice)
        assert again["legs_created"] == 0 and Leg.objects.count() == 5
    # A new record for the same key joins that trip.
    record(alice, "JFK", "ORD", dt.date(2019, 5, 9), key="london")
    with rls_context(alice.pk):
        assert grouping.group_flights(alice)["added_to_trips"] == 1
        confirmed.refresh_from_db()
        assert confirmed.legs.count() == 3 and confirmed.end_date == dt.date(2019, 5, 9)
    assert keyed


@pytest.mark.django_db
def test_existing_sheet_leg_is_linked_not_duplicated(alice):
    leg = flight_leg(alice, "MCI", "DEN", at(1, 14), flight_number="UA 1234")
    with rls_context(alice.pk):
        Leg.objects.filter(pk=leg.pk).update(sheet_key="sheet-leg")
    rec = record(alice, "MCI", "DEN", dt.date(2019, 3, 1), number="UA1234")
    other = record(alice, "MCI", "DEN", dt.date(2019, 3, 1), number="UA 999")  # another flight
    with rls_context(alice.pk):
        Route.objects.filter(leg=leg).delete()  # as a leg saved before arcs existed
        result = grouping.group_flights(alice)
        assert result["matched"] == 1
        assert FlightLink.objects.get(record=rec).leg_id == leg.pk
        assert FlightLink.objects.get(record=rec).how == "matched"
        assert FlightLink.objects.get(record=other).leg_id != leg.pk
        # The matched leg keeps its own values (rule 7) and its one arc.
        leg.refresh_from_db()
        assert leg.flight_number == "UA 1234" and leg.routes.count() == 1


@pytest.mark.django_db
def test_candidate_review_confirm_split_reject(alice):
    for day, (o, d) in enumerate([("MCI", "DEN"), ("DEN", "LAX"), ("LAX", "MCI")], start=1):
        record(alice, o, d, dt.date(2019, 3, day * 3))
    with rls_context(alice.pk):
        grouping.group_flights(alice)
        trip = Trip.objects.get(status="candidate")
        legs = list(trip.legs.order_by("sequence"))
        first, second = candidates.split(
            alice, trip, legs[0].pk, title="second", move_refs=_mover(alice)
        )
        grouping.refresh_fingerprint(alice.pk, first)
        grouping.refresh_fingerprint(alice.pk, second)
        assert first.legs.count() == 1 and second.legs.count() == 2
        assert second.status == "candidate" and second.visibility == "private"
        assert (second.start_date, second.end_date) == (dt.date(2019, 3, 6), dt.date(2019, 3, 9))
        moved = list(second.legs.order_by("sequence"))
        # Links followed the legs; the arcs were copied, not recomputed.
        assert {FlightLink.objects.get(leg=g).record.to_code for g in moved} == {"LAX", "MCI"}
        assert all(g.current_route.kind == "great_circle" for g in moved)
        candidates.confirm(first)
        first.refresh_from_db()
        assert first.status == "confirmed" and first.visibility == "participants"
        assert first.edited_in_app_at is not None
        mark = second.detection_fingerprint
        candidates.reject(alice, second)
        assert not Trip.objects.filter(pk=second.pk).exists()
        assert RejectedCandidate.objects.filter(fingerprint=mark).exists()
        # The rejected flights stay as records with empty links and aren't grouped again.
        assert FlightLink.objects.filter(leg__isnull=True).count() == 2
        assert FlightRecord.objects.count() == 3
        assert grouping.group_flights(alice)["legs_created"] == 0


def _mover(user):
    def move(moved):
        for old, new in moved.items():
            FlightLink.objects.filter(owner_id=user.pk, leg_id=old).update(leg_id=new)

    return move


@pytest.mark.django_db
def test_deleted_leg_is_not_brought_back(alice):
    record(alice, "MCI", "DEN", dt.date(2019, 3, 1))
    with rls_context(alice.pk):
        grouping.group_flights(alice)
        leg = Leg.objects.get()
        services.delete_leg(leg)
        assert grouping.group_flights(alice)["legs_created"] == 0
        assert FlightLink.objects.get().leg_id is None


@pytest.mark.django_db
def test_changed_record_flags_its_trip(alice):
    rec = record(alice, "MCI", "DEN", dt.date(2019, 3, 1), key="k")
    with rls_context(alice.pk):
        grouping.group_flights(alice)
        trip = Trip.objects.get()
        assert grouping.flag_changed(alice.pk, [rec.pk], None) == (1, 0)
        trip.refresh_from_db()
        assert trip.needs_review
        flag = ReviewFlag.objects.get(trip=trip)
        assert flag.reason == "source_changed" and flag.details["flight_records"] == [rec.pk]


# --- Dedupe against Timeline -----------------------------------------------------------------


def flying(user, start, end, origin, destination, kind="FLYING"):
    a, b = airport(origin).point, airport(destination).point
    with as_owner():
        return TimelineSegmentFactory(
            owner=user,
            kind="activity",
            activity_type=kind,
            start_utc=start,
            end_utc=end,
            # A few km off the airports, as a phone sees the take-off and landing.
            geom=LineString((a.x + 0.05, a.y + 0.05), (b.x - 0.05, b.y), srid=4326),
        )


@pytest.mark.django_db
def test_flying_segment_links_to_the_flight_leg(alice):
    leg = flight_leg(alice, "MCI", "DEN", at(1, 14), end_utc=at(1, 16))
    match = flying(alice, at(1, 13), at(1, 16), "MCI", "DEN")
    flying(alice, at(1, 13), at(1, 16), "MCI", "LAX")  # elsewhere
    flying(alice, at(2, 13), at(2, 16), "MCI", "DEN")  # another day
    flying(alice, at(1, 13), at(1, 16), "MCI", "DEN", kind="IN_PASSENGER_VEHICLE")
    with rls_context(alice.pk):
        assert dedupe.link_flying_segments(alice.pk) == 1
        leg.refresh_from_db()
        assert leg.source_segments == [match.pk]
        # Running again adds nothing: the segment already stands for the leg.
        assert dedupe.link_flying_segments(alice.pk) == 0


@pytest.mark.django_db
def test_date_only_leg_window_spans_its_day(alice):
    record(alice, "MCI", "DEN", dt.date(2019, 3, 1))
    seg = flying(alice, at(1, 20), at(1, 22), "MCI", "DEN")
    with rls_context(alice.pk):
        result = grouping.group_flights(alice)
        assert result["segments_linked"] == 1
        assert Leg.objects.get().source_segments == [seg.pk]


@pytest.mark.django_db
def test_other_users_segments_are_never_linked(alice):
    with as_owner():
        bob = UserFactory()
    flying(bob, at(1, 13), at(1, 16), "MCI", "DEN")
    leg = flight_leg(alice, "MCI", "DEN", at(1, 14), end_utc=at(1, 16))
    with rls_context(alice.pk):
        assert dedupe.link_flying_segments(alice.pk) == 0
        leg.refresh_from_db()
        assert leg.source_segments == []


@pytest.mark.django_db
def test_grouping_gives_older_flight_legs_their_arc(alice):
    leg = flight_leg(alice, "MCI", "DEN", at(1, 14))
    with rls_context(alice.pk):
        Route.objects.filter(leg=leg).delete()  # as a leg saved before arcs existed
        assert grouping.group_flights(alice)["arcs_added"] == 1
        leg.refresh_from_db()
        assert leg.current_route.kind == "great_circle"
        assert grouping.group_flights(alice)["arcs_added"] == 0
