"""Territories visited (item 28, statistics.md §15.2, D-180), on SYNTHETIC box boundaries
(tests/territory_data.py): stops and leg ends count as stopped in; saved routes of ground legs
count as passed through; flights count only their airports; per person by participation; the
cache refreshes only changed trips and a rebuild is idempotent. Runs as `travel_app` with the
owner's RLS context, like the job."""

import datetime as dt

import pytest
from django.contrib.gis.geos import LineString, MultiLineString, Point
from django.utils import timezone

from tests.factories import (
    LegFactory,
    ParticipantFactory,
    PersonFactory,
    TripFactory,
    user_with_person,
)
from tests.helpers import as_owner
from tests.territory_data import (
    COLUMBIA,
    KANSAS_CITY,
    MID_PACIFIC_XA,
    ON_STATE_LINE,
    SALINA,
    TOKYO,
    WICHITA,
    make_world,
)
from travel.core.rls import rls_context
from travel.geo import territories as geo_territories
from travel.geo.models import Territory
from travel.stats.models import TerritoryVisit, TripTerritoryState
from travel.stats.territories import refresh_owner, stale_owners
from travel.trips.models import Leg, LegParticipantOverride, Place, Route, Stop, Trip

pytestmark = pytest.mark.django_db


@pytest.fixture
def world():
    return make_world()


@pytest.fixture
def owner():
    with as_owner():
        return user_with_person(display_name="Synthetic owner")


def refresh(user, **kwargs):
    with rls_context(user.pk):
        return refresh_owner(user.pk, **kwargs)


def visited(person, mode="through", level=None, trip=None):
    """{(level, code)} of a person's rows, read as the owner role (no RLS)."""
    with as_owner():
        rows = TerritoryVisit.objects.filter(person=person, mode=mode)
        if level:
            rows = rows.filter(level=level)
        if trip:
            rows = rows.filter(trip=trip)
        return {(r.level, r.code) for r in rows}


def codes(person, level, mode="through"):
    return {code for _, code in visited(person, mode, level)}


def line(*points, srid=4326):
    return MultiLineString(LineString(*[p.coords for p in points], srid=srid), srid=srid)


def make_trip(owner, *, people=(), **kwargs):
    with as_owner():
        trip = TripFactory(owner=owner, **kwargs)
        for person in people:
            ParticipantFactory(trip=trip, person=person, added_by=owner)
    return trip


def stop(trip, point, *, kind="destination", name="", codes=None, **times):
    with as_owner():
        place = Place.objects.create(owner=trip.owner, name=name or "Synthetic", point=point)
        if codes is not None:
            country, region, county = codes
            Place.objects.filter(pk=place.pk).update(
                country_code=country,
                region_code=region,
                county_geoid=county,
                geocoded_at=timezone.now(),
            )
        return Stop.objects.create(trip=trip, place=place, kind=kind, author=trip.owner, **times)


def leg(trip, *, mode="drive", origin=None, destination=None, geom=None, **kwargs):
    with as_owner():
        leg = LegFactory(
            trip=trip, mode=mode, origin_stop=origin, destination_stop=destination, **kwargs
        )
        if geom is not None:
            route = Route.objects.create(
                leg=leg,
                version=1,
                geom=geom,
                kind=Route.Kind.GREAT_CIRCLE if mode == "flight" else Route.Kind.ROUTED,
                produced_at=timezone.now(),
                created_by=trip.owner,
                length_m=1.0,
            )
            Leg.objects.filter(pk=leg.pk).update(current_route=route)
            leg.current_route = route
    return leg


# --- Geometry ------------------------------------------------------------------------------------


def test_a_route_crossing_a_state_line_passes_through_both_states(world, owner):
    trip = make_trip(owner, people=[owner.person])
    a, b = stop(trip, WICHITA), stop(trip, COLUMBIA)
    leg(trip, origin=a, destination=b, geom=line(WICHITA, KANSAS_CITY, COLUMBIA))
    refresh(owner)
    person = owner.person
    assert codes(person, "region") == {"US-KS", "US-MO"}
    assert codes(person, "country") == {"US"}
    # The route crosses Jackson county on the state line; only Wichita is a stop with a county.
    assert codes(person, "county") == {"20173", "29095"}
    assert codes(person, "county", "stopped") == {"20173"}
    assert codes(person, "region", "stopped") == {"US-KS", "US-MO"}


def test_a_route_inside_one_state_stays_there(world, owner):
    trip = make_trip(owner, people=[owner.person])
    leg(trip, geom=line(WICHITA, SALINA))
    refresh(owner)
    assert codes(owner.person, "region") == {"US-KS"}
    # A leg without stops: its route's ends are its ends (stopped in).
    assert codes(owner.person, "county", "stopped") == {"20173"}


def test_a_stop_on_a_border_counts_in_exactly_one_state(world, owner):
    trip = make_trip(owner, people=[owner.person])
    stop(trip, ON_STATE_LINE)  # geocoded now (no stored codes): the smaller box wins
    refresh(owner)
    assert codes(owner.person, "region", "stopped") == {"US-KS"}
    assert codes(owner.person, "region") == {"US-KS"}
    assert codes(owner.person, "country") == {"US"}


def test_stored_place_codes_are_trusted(world, owner):
    """A place keeps the codes it was geocoded with (D-170), so stats agree with its label."""
    trip = make_trip(owner, people=[owner.person])
    stop(trip, ON_STATE_LINE, codes=("US", "US-MO", ""))
    refresh(owner)
    assert codes(owner.person, "region", "stopped") == {"US-MO"}


def test_an_antimeridian_flight_counts_only_its_airports(world, owner):
    trip = make_trip(owner, people=[owner.person])
    arc = MultiLineString(
        LineString((139.78, 35.55), (180.0, 50.0), srid=4326),
        LineString((-180.0, 50.0), (-160.0, 50.0), (-97.3375, 37.6922), srid=4326),
        srid=4326,
    )
    leg(
        trip,
        mode="flight",
        geom=arc,
        origin_airport=world.hnd,
        destination_airport=world.ict,
    )
    refresh(owner)
    assert codes(owner.person, "country") == {"XJ", "US"}  # not XA under the arc
    assert codes(owner.person, "country", "stopped") == {"XJ", "US"}
    assert codes(owner.person, "region", "stopped") == {"XJ-13", "US-KS"}
    assert codes(owner.person, "county", "stopped") == {"20173"}


def test_a_flight_with_stops_and_no_airports_counts_its_stops(world, owner):
    trip = make_trip(owner, people=[owner.person])
    a, b = stop(trip, TOKYO), stop(trip, WICHITA)
    leg(trip, mode="flight", origin=a, destination=b, geom=line(TOKYO, MID_PACIFIC_XA, WICHITA))
    refresh(owner)
    assert codes(owner.person, "country") == {"XJ", "US"}


def test_a_boat_across_the_antimeridian_counts_what_it_crosses(world, owner):
    trip = make_trip(owner, people=[owner.person])
    split = MultiLineString(
        LineString((170.0, 50.0), (180.0, 50.0), srid=4326),
        LineString((-180.0, 50.0), (-155.0, 50.0), srid=4326),
        srid=4326,
    )
    leg(trip, mode="boat", geom=split)
    refresh(owner)
    assert "XA" in codes(owner.person, "country")


def test_a_route_drawn_across_the_antimeridian_as_one_line_takes_the_short_way(world, owner):
    trip = make_trip(owner, people=[owner.person])
    leg(trip, mode="boat", geom=line(Point(179.0, 10.0), Point(-179.0, 10.0)))
    refresh(owner)
    assert "XZ" not in codes(owner.person, "country")  # on lon 0, the long way round


# --- Stops: dwell, waypoints ------------------------------------------------------------------


def test_short_stops_and_waypoints_only_pass_through(world, owner):
    trip = make_trip(owner, people=[owner.person])
    arrive = dt.datetime(2024, 5, 2, 15, 0, tzinfo=dt.UTC)
    stop(trip, KANSAS_CITY, arrive_utc=arrive, depart_utc=arrive + dt.timedelta(minutes=20))
    stop(trip, COLUMBIA, kind="waypoint")
    stop(trip, WICHITA, arrive_utc=arrive, depart_utc=arrive + dt.timedelta(minutes=30))
    refresh(owner)
    assert codes(owner.person, "county", "stopped") == {"20173"}
    assert codes(owner.person, "region", "stopped") == {"US-KS"}
    assert codes(owner.person, "county") == {"20173", "29095"}
    assert codes(owner.person, "region") == {"US-KS", "US-MO"}


def test_a_stop_without_times_counts_as_stopped(world, owner):
    trip = make_trip(owner, people=[owner.person])
    stop(trip, KANSAS_CITY)
    refresh(owner)
    assert codes(owner.person, "county", "stopped") == {"29095"}


# --- People --------------------------------------------------------------------------------------


def test_each_person_counts_the_legs_they_were_on(world, owner):
    with as_owner():
        kid, friend = PersonFactory(created_by=owner), PersonFactory(created_by=owner)
    trip = make_trip(owner, people=[owner.person, kid])
    a, b = stop(trip, WICHITA), stop(trip, SALINA)
    leg(trip, origin=a, destination=b, geom=line(WICHITA, SALINA))
    mo = leg(trip, geom=line(SALINA, KANSAS_CITY, COLUMBIA))
    with as_owner():
        # The kid stayed home on the Missouri leg; a friend came along only on it.
        LegParticipantOverride.objects.create(leg=mo, person=kid, include=False, set_by=owner)
        LegParticipantOverride.objects.create(leg=mo, person=friend, include=True, set_by=owner)
    refresh(owner)
    assert codes(owner.person, "region") == {"US-KS", "US-MO"}
    assert codes(kid, "region") == {"US-KS"}
    # The friend: the Missouri leg and its ends, not the trip's stops in Wichita and Salina.
    assert codes(friend, "region") == {"US-KS", "US-MO"}
    assert codes(friend, "county") == {"29095"}
    assert codes(friend, "region", "stopped") == {"US-KS", "US-MO"}


def test_a_contributed_leg_counts_for_its_author_only(world, owner):
    with as_owner():
        bob = user_with_person(display_name="Synthetic Bob")
    trip = make_trip(owner, people=[owner.person, bob.person])
    leg(
        trip,
        author=bob,
        is_contribution=True,
        participant_scope=Leg.ParticipantScope.AUTHOR,
        geom=line(KANSAS_CITY, COLUMBIA),
    )
    refresh(owner)
    assert codes(bob.person, "region") == {"US-MO"}
    assert codes(owner.person, "region") == set()


def test_the_owner_counts_only_as_a_participant(world, owner):
    trip = make_trip(owner)  # the owner didn't add themselves
    stop(trip, WICHITA)
    refresh(owner)
    assert visited(owner.person) == set()


def test_candidate_trips_do_not_count(world, owner):
    trip = make_trip(owner, people=[owner.person], status=Trip.Status.CANDIDATE)
    stop(trip, WICHITA)
    refresh(owner)
    assert visited(owner.person) == set()


def test_dates_are_the_local_days_of_the_visits(world, owner):
    trip = make_trip(
        owner, people=[owner.person], start_date=dt.date(2023, 12, 30), end_date=dt.date(2024, 1, 2)
    )
    # 2024-01-01 03:00 UTC is still 31 December in Kansas.
    stop(
        trip,
        WICHITA,
        arrive_utc=dt.datetime(2024, 1, 1, 3, tzinfo=dt.UTC),
        tz="America/Chicago",
    )
    stop(trip, KANSAS_CITY, arrive_utc=dt.datetime(2024, 1, 2, 18, tzinfo=dt.UTC), tz="UTC")
    refresh(owner)
    with as_owner():
        rows = {
            r.code: (r.first_date, r.last_date)
            for r in TerritoryVisit.objects.filter(person=owner.person, mode="stopped")
        }
    assert rows["US-KS"] == (dt.date(2023, 12, 31), dt.date(2023, 12, 31))
    assert rows["US"] == (dt.date(2023, 12, 31), dt.date(2024, 1, 2))


# --- Cache: refresh and rebuild ------------------------------------------------------------------


def _all_rows():
    with as_owner():
        return sorted(
            TerritoryVisit.objects.values_list(
                "trip_id", "person_id", "level", "code", "mode", "first_date", "last_date"
            )
        )


def test_rebuild_is_idempotent_and_refresh_skips_unchanged_trips(world, owner):
    trip = make_trip(owner, people=[owner.person])
    a, b = stop(trip, WICHITA), stop(trip, COLUMBIA)
    leg(trip, origin=a, destination=b, geom=line(WICHITA, KANSAS_CITY, COLUMBIA))
    other = make_trip(owner, people=[owner.person])
    stop(other, SALINA)

    first = refresh(owner)
    assert (first.trips, first.recomputed) == (2, 2)
    rows = _all_rows()
    assert rows

    again = refresh(owner)
    assert again.recomputed == 0
    assert _all_rows() == rows
    full = refresh(owner, force=True)
    assert full.recomputed == 2
    assert _all_rows() == rows


def test_a_new_route_version_recomputes_only_its_trip(world, owner):
    trip = make_trip(owner, people=[owner.person])
    drive = leg(trip, geom=line(WICHITA, SALINA))
    other = make_trip(owner, people=[owner.person])
    stop(other, SALINA)
    refresh(owner)
    assert codes(owner.person, "region") == {"US-KS"}
    with as_owner():
        v2 = Route.objects.create(
            leg=drive,
            version=2,
            geom=line(WICHITA, KANSAS_CITY, COLUMBIA),
            kind=Route.Kind.HAND_EDITED,
            produced_at=timezone.now(),
            created_by=owner,
            length_m=2.0,
        )
        Leg.objects.filter(pk=drive.pk).update(current_route=v2)
    with rls_context(owner.pk):
        assert stale_owners([trip.pk, other.pk]) == {owner.pk: 1}
    assert refresh(owner).recomputed == 1
    assert codes(owner.person, "region") == {"US-KS", "US-MO"}
    with as_owner():
        assert Route.objects.filter(leg=drive).count() == 2  # versions untouched (rule 5)


def test_participation_and_stop_changes_are_picked_up(world, owner):
    with as_owner():
        kid = PersonFactory(created_by=owner)
    trip = make_trip(owner, people=[owner.person])
    s = stop(trip, WICHITA)
    refresh(owner)
    assert visited(kid) == set()
    with as_owner():
        ParticipantFactory(trip=trip, person=kid, added_by=owner)
    refresh(owner)
    assert codes(kid, "county") == {"20173"}
    with as_owner():
        Place.objects.filter(pk=s.place_id).update(point=KANSAS_CITY)
    assert refresh(owner).recomputed == 1
    assert codes(kid, "county") == {"29095"}


def test_a_deleted_trip_takes_its_rows_with_it(world, owner):
    trip = make_trip(owner, people=[owner.person])
    stop(trip, WICHITA)
    refresh(owner)
    with as_owner():
        Trip.objects.filter(pk=trip.pk).delete()
        assert not TerritoryVisit.objects.exists()
        assert not TripTerritoryState.objects.exists()


def test_a_boundary_rebuild_makes_every_trip_stale(world, owner):
    trip = make_trip(owner, people=[owner.person])
    stop(trip, WICHITA)
    refresh(owner)
    with as_owner():
        geo_territories.build()
    with rls_context(owner.pk):
        assert stale_owners([trip.pk]) == {owner.pk: 1}
    assert refresh(owner).recomputed == 1


def test_without_territories_nothing_is_computed(owner):
    trip = make_trip(owner, people=[owner.person])
    stop(trip, WICHITA)
    result = refresh(owner)
    assert result.boundaries_missing and result.recomputed == 0
    with rls_context(owner.pk):
        assert stale_owners([trip.pk]) == {}


@pytest.mark.django_db(transaction=True)
def test_the_job_runs_for_every_member(world, owner):
    from travel.core import jobs

    trip = make_trip(owner, people=[owner.person])
    stop(trip, WICHITA)
    assert jobs.REGISTRY["territory_stats"].scheduled
    summary = jobs.run_job("territory_stats")
    assert summary.failed == 0 and summary.succeeded >= 1
    assert codes(owner.person, "region") == {"US-KS"}


def test_build_makes_one_territory_per_code_with_pieces(world):
    with as_owner():
        assert set(Territory.objects.filter(level="region").values_list("code", flat=True)) == {
            "US-KS",
            "US-MO",
            "XJ-13",
        }
        county = Territory.objects.get(level="county", code="29095")
        assert (county.name, county.country_code, county.region_code) == (
            "Synth Jackson County",
            "US",
            "US-MO",
        )
        assert county.pieces.exists() and county.display_geom is not None
