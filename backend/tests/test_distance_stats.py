"""Distances and flight statistics (item 29, statistics.md §15.3, D-210), on SYNTHETIC trips and
the small airport subset (tests/fixtures/flights): each leg's current route version only (older
versions ignored), flights by great circle between their airports (the short way across the
antimeridian), legs without a length left out and counted, per person by effective
participation, by local start year. Runs as `travel_app` under the caller's RLS context."""

import datetime as dt

import pytest
from django.contrib.gis.geos import LineString, MultiLineString
from django.db import connection
from django.utils import timezone

from tests.factories import LegFactory, ParticipantFactory, TripFactory, user_with_person
from tests.flight_data import load_reference
from tests.helpers import as_owner
from travel.core.rls import rls_context
from travel.flights.models import FlightLink, FlightRecord
from travel.geo.models import AircraftType, Airline, Airport
from travel.stats.distances import distance_summary, flight_summary, person_legs
from travel.trips.great_circle import geodesic, split_antimeridian
from travel.trips.models import Leg, LegParticipantOverride, Route, Trip
from travel.trips.route_versions import _length_m
from travel.vehicles.models import Vehicle, VehicleOwnership

pytestmark = pytest.mark.django_db

WICHITA = (-97.3375, 37.6922)
TOPEKA = (-95.689, 39.0473)
SALINA = (-97.6114, 38.8403)


@pytest.fixture
def owner():
    with as_owner():
        return user_with_person(display_name="Synthetic owner")


@pytest.fixture
def airports():
    load_reference()
    with as_owner():
        return {a.iata_code: a for a in Airport.objects.exclude(iata_code="")}


def trip(owner, *, people=None, **kwargs):
    with as_owner():
        t = TripFactory(owner=owner, **kwargs)
        for person in [owner.person] if people is None else people:
            ParticipantFactory(trip=t, person=person, added_by=owner)
        return t


def leg(t, **kwargs):
    with as_owner():
        return LegFactory(trip=t, author=t.owner, **kwargs)


def route(lg, coords_parts, version=1, current=True):
    """A saved version with its length measured as every saving path does
    (`ST_Length(geom::geography)`, route_versions._length_m)."""
    geom = MultiLineString(*[LineString(p, srid=4326) for p in coords_parts], srid=4326)
    with as_owner():
        r = Route.objects.create(
            leg=lg,
            version=version,
            geom=geom,
            kind=Route.Kind.ROUTED,
            produced_at=timezone.now(),
            created_by=lg.author,
            length_m=_length_m(geom),
        )
        if current:
            Leg.objects.filter(pk=lg.pk).update(current_route=r)
        return r


def geodesic_m(a, b) -> float:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT ST_Distance(ST_MakePoint(%s, %s)::geography, ST_MakePoint(%s, %s)::geography)",
            [*a, *b],
        )
        return cursor.fetchone()[0]


def legs_of(user, person=None):
    with rls_context(user.pk):
        return person_legs(user, person or user.person)


def by_mode(summary):
    return {row["mode"]: row["distance_m"] for row in summary["by_mode"]}


def test_only_the_current_route_version_counts(owner):
    t = trip(owner)
    lg = leg(t)
    route(lg, [[WICHITA, TOPEKA]], version=1)
    route(lg, [[WICHITA, SALINA, TOPEKA]], version=2)  # the edit: current
    route(leg(t, mode="train"), [[WICHITA, SALINA]], version=1, current=False)  # never current
    summary = distance_summary(legs_of(owner), None)
    expected = geodesic_m(WICHITA, SALINA) + geodesic_m(SALINA, TOPEKA)
    assert by_mode(summary) == {"drive": pytest.approx(expected, rel=1e-6)}
    assert summary["total_m"] == pytest.approx(expected, rel=1e-6)
    # The train leg has no current version: left out, and said so.
    assert summary["excluded"] == {"legs": 1, "by_mode": [{"mode": "train", "legs": 1}]}
    assert summary["legs"] == 1


def test_flights_use_the_great_circle_between_their_airports(owner, airports):
    t = trip(owner)
    mci, den = airports["MCI"], airports["DEN"]
    flight = leg(t, mode="flight", origin_airport=mci, destination_airport=den)
    # A hand-drawn detour is the leg's current route; the statistics still take the great circle.
    route(flight, [[mci.point.coords, (-100.0, 45.0), den.point.coords]])
    legs = legs_of(owner)
    assert legs[0].basis == "great_circle"
    expected = geodesic_m(mci.point.coords, den.point.coords)
    assert legs[0].distance_m == pytest.approx(expected, rel=1e-9)
    assert 850_000 < expected < 900_000  # MCI-DEN is about 533 mi


def test_an_antimeridian_flight_takes_the_short_way(owner, airports):
    t = trip(owner)
    lax, hkg = airports["LAX"], airports["HKG"]
    flight = leg(t, mode="flight", origin_airport=lax, destination_airport=hkg)
    # Its stored arc is split at ±180° (flights.md §12.4).
    coords, _ = geodesic(lax.point.coords, hkg.point.coords)
    parts = split_antimeridian(coords)
    assert len(parts) == 2
    route(flight, parts)
    gc = legs_of(owner)[0]
    assert gc.basis == "great_circle"
    assert 11_500_000 < gc.distance_m < 11_800_000  # about 7,260 mi, not the 28,000 km way round
    # A flight without airports falls back to its current route: the split arc measures the same.
    with as_owner():
        Leg.objects.filter(pk=flight.pk).update(origin_airport=None, destination_airport=None)
    arc = legs_of(owner)[0]
    assert arc.basis == "route"
    assert arc.distance_m == pytest.approx(gc.distance_m, rel=1e-3)


def test_participants_follow_effective_leg_participation(owner):
    with as_owner():
        bob = user_with_person(display_name="Synthetic Bob")
        carol = user_with_person(display_name="Synthetic Carol")
    t = trip(owner, people=[owner.person, bob.person])
    shared = leg(t)
    route(shared, [[WICHITA, TOPEKA]])
    skipped = leg(t)  # Bob stayed behind
    route(skipped, [[TOPEKA, SALINA]])
    joined = leg(t)  # Carol joined for one leg
    route(joined, [[SALINA, WICHITA]])
    own = leg(t, participant_scope=Leg.ParticipantScope.AUTHOR)  # only its author
    route(own, [[WICHITA, SALINA]])
    with as_owner():
        LegParticipantOverride.objects.create(
            leg=skipped, person=bob.person, include=False, set_by=owner
        )
        LegParticipantOverride.objects.create(
            leg=joined, person=carol.person, include=True, set_by=owner
        )

    def ids(person):
        return {lg.id for lg in legs_of(owner, person)}

    assert ids(owner.person) == {shared.id, skipped.id, joined.id, own.id}
    assert ids(bob.person) == {shared.id, joined.id}
    assert ids(carol.person) == {joined.id}


def test_years_use_the_local_start_day_and_candidates_dont_count(owner):
    t = trip(owner, start_date=dt.date(2024, 1, 5))
    # 03:00 UTC on New Year's Day is still 2023 in Kansas.
    new_year = leg(
        t,
        start_utc=dt.datetime(2024, 1, 1, 3, tzinfo=dt.UTC),
        end_utc=dt.datetime(2024, 1, 1, 5, tzinfo=dt.UTC),
        start_tz="America/Chicago",
    )
    route(new_year, [[WICHITA, TOPEKA]])
    untimed = leg(t, start_utc=None, end_utc=None)  # the trip's start date
    route(untimed, [[TOPEKA, SALINA]])
    candidate = trip(owner, status=Trip.Status.CANDIDATE)
    route(leg(candidate), [[WICHITA, SALINA]])

    legs = legs_of(owner)
    assert {lg.id: lg.day.year for lg in legs} == {new_year.id: 2023, untimed.id: 2024}
    summary = distance_summary(legs, 2023)
    assert summary["legs"] == 1
    assert summary["total_m"] == pytest.approx(geodesic_m(WICHITA, TOPEKA), rel=1e-6)
    assert summary["years"] == [2024, 2023]
    # By year lists every year whatever the filter.
    assert [row["year"] for row in summary["by_year"]] == [2024, 2023]


def test_vehicles_group_their_legs(owner):
    with as_owner():
        car = Vehicle.objects.create(nickname="Synthetic car", created_by=owner)
        VehicleOwnership.objects.create(vehicle=car, owner_person=owner.person, created_by=owner)
    t = trip(owner)
    route(leg(t, vehicle=car), [[WICHITA, TOPEKA]])
    route(leg(t, vehicle=car), [[TOPEKA, SALINA]])
    route(leg(t), [[SALINA, WICHITA]])
    summary = distance_summary(legs_of(owner), None)
    assert [(r["vehicle_id"], r["legs"]) for r in summary["by_vehicle"]] == [(car.pk, 2)]
    assert summary["by_vehicle"][0]["distance_m"] == pytest.approx(
        geodesic_m(WICHITA, TOPEKA) + geodesic_m(TOPEKA, SALINA), rel=1e-6
    )


def test_flight_summary(owner, airports):
    with as_owner():
        aa = Airline.objects.get(iata="AA")
        a320 = AircraftType.objects.get(icao="A320")
    t = trip(owner)
    mci, den, lax = airports["MCI"], airports["DEN"], airports["LAX"]
    out = leg(
        t,
        mode="flight",
        origin_airport=mci,
        destination_airport=den,
        airline=aa,
        aircraft_type=a320,
        cabin_class="economy",
        flight_number="AA1",
    )
    back = leg(t, mode="flight", origin_airport=den, destination_airport=mci)
    on = leg(t, mode="flight", origin_airport=den, destination_airport=lax, cabin_class="first")
    leg(t, mode="flight")  # no airports: counted, not measured
    # The return's airline and class come from its linked flight record (blank on the leg).
    with as_owner():
        record = FlightRecord.objects.create(
            owner=owner,
            row_key="k",
            content_hash="h",
            row_number=1,
            status="resolved",
            airline=aa,
            cabin_class="business",
        )
        FlightLink.objects.create(owner=owner, record=record, leg=back, how="created")

    s = flight_summary(legs_of(owner), None)
    assert s["flights"] == 4 and s["measured"] == 3
    assert s["departures"] == {mci.pk: 1, den.pk: 2}
    assert s["arrivals"] == {den.pk: 1, mci.pk: 1, lax.pk: 1}
    assert s["airlines"] == {aa.pk: 2, None: 2}
    assert s["aircraft"] == {a320.pk: 1, None: 3}
    assert s["cabins"] == {"economy": 1, "business": 1, "first": 1, "": 1}
    pair = tuple(sorted((mci.pk, den.pk)))
    assert s["routes"][pair]["flights"] == 2  # either direction
    assert s["longest"].id == on.id
    assert s["shortest"].id in (out.id, back.id)
    assert s["distance_m"] == pytest.approx(
        2 * geodesic_m(mci.point.coords, den.point.coords)
        + geodesic_m(den.point.coords, lax.point.coords),
        rel=1e-6,
    )
    # Distances count flights too, by mode.
    assert set(by_mode(distance_summary(legs_of(owner), None))) == {"flight"}
