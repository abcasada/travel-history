"""Territory statistics at a realistic size (work-order item 28, D-180), on the real boundaries.

SYNTHETIC: a throwaway account with random trips; no real history is involved, and everything
runs in one transaction that is rolled back at the end, so nothing is left behind.

    ./dev shell -c "import runpy; runpy.run_path('tests/scale/territory_scale.py',
                    run_name='__main__')"   (one line)

Needs the boundaries (`./dev load-reference`), so it runs on a dev or lane stack. Builds
TRIPS_US road trips of 1-3 legs (300-1500 km each, a vertex every ~150 m with some wiggle, like
a routed or GPS geometry), TRIPS_EU road trips across Europe and TRIPS_FLIGHT two-leg flights
between random large airports with great-circle arcs; every stop's place has its codes, as
places geocoded on save do (D-170). Then times, as `travel_app` under the account's RLS context:
a full recompute, a refresh with nothing changed, the API's stale check and its aggregation.
Not collected by pytest (no test_ prefix).
"""

from __future__ import annotations

import math
import random
import time

TRIPS_US = 300
TRIPS_EU = 60
TRIPS_FLIGHT = 100
STEP_KM = 0.15


def _path(rng, start, end, step_km=STEP_KM):
    """A wiggly line from start to end with a vertex every step_km."""
    (x0, y0), (x1, y1) = start, end
    km = math.hypot((x1 - x0) * 111 * math.cos(math.radians((y0 + y1) / 2)), (y1 - y0) * 111)
    n = max(2, int(km / step_km))
    phase, amp = rng.random() * 6.28, rng.uniform(0.05, 0.4)
    points = []
    for i in range(n + 1):
        t = i / n
        bend = amp * math.sin(phase + t * 9) * math.sin(math.pi * t)
        points.append((x0 + (x1 - x0) * t + bend, y0 + (y1 - y0) * t - bend / 2))
    return points


def _random_point(rng, box):
    west, south, east, north = box
    return (rng.uniform(west, east), rng.uniform(south, north))


def main() -> None:
    from django.contrib.gis.geos import LineString, MultiLineString, Point
    from django.db import connection, transaction
    from django.utils import timezone

    from tests.factories import ParticipantFactory, TripFactory, user_with_person
    from travel.core.rls import rls_context
    from travel.geo import territories as geo_territories
    from travel.geo.models import Airport
    from travel.geo.reverse import area_codes
    from travel.stats.models import TerritoryVisit
    from travel.stats.territories import refresh_owner, stale_owners
    from travel.trips.great_circle import geodesic, split_antimeridian
    from travel.trips.models import Leg, Place, Route, Stop

    if not geo_territories.is_built():
        raise SystemExit("no territories: run ./dev load-reference (or build_territories) first")
    rng = random.Random(28)  # noqa: S311 (synthetic test data, not secrets)
    with transaction.atomic():
        started = time.monotonic()
        user = user_with_person(display_name="Synthetic territory scale")
        airports = list(
            Airport.objects.filter(type="large_airport", scheduled_service=True)
            .exclude(iata_code="")
            .values_list("pk", "point")[:400]
        )
        vertices = 0
        legs = 0

        def place(point):
            codes = area_codes(*point)
            return Place.objects.create(
                owner=user,
                name="Synthetic stop",
                point=Point(*point, srid=4326),
                country_code=codes.country,
                region_code=codes.region,
                county_geoid=codes.county,
                geocoded_at=timezone.now(),
            )

        def road_trip(box, legs_n):
            nonlocal vertices, legs
            trip = TripFactory(owner=user)
            ParticipantFactory(trip=trip, person=user.person, added_by=user)
            here = _random_point(rng, box)
            stop = Stop.objects.create(trip=trip, place=place(here), kind="lodging", author=user)
            for seq in range(1, legs_n + 1):
                there = _random_point(rng, box)
                nxt = Stop.objects.create(
                    trip=trip, place=place(there), kind="lodging", author=user
                )
                coords = _path(rng, here, there)
                leg = Leg.objects.create(
                    trip=trip,
                    sequence=seq,
                    mode="drive",
                    author=user,
                    origin_stop=stop,
                    destination_stop=nxt,
                )
                route = Route.objects.create(
                    leg=leg,
                    version=1,
                    geom=MultiLineString(LineString(coords, srid=4326), srid=4326),
                    kind=Route.Kind.ROUTED,
                    produced_at=timezone.now(),
                    created_by=user,
                    length_m=1.0,
                )
                Leg.objects.filter(pk=leg.pk).update(current_route=route)
                vertices += len(coords)
                legs += 1
                here, stop = there, nxt

        for _ in range(TRIPS_US):
            road_trip((-122, 30, -72, 47), rng.randint(1, 3))
        for _ in range(TRIPS_EU):
            road_trip((-2, 42, 22, 54), rng.randint(1, 3))
        for _ in range(TRIPS_FLIGHT):
            trip = TripFactory(owner=user)
            ParticipantFactory(trip=trip, person=user.person, added_by=user)
            (a, pa), (b, pb) = rng.sample(airports, 2)
            for seq, (o, d, po, pd) in enumerate(((a, b, pa, pb), (b, a, pb, pa)), start=1):
                leg = Leg.objects.create(
                    trip=trip,
                    sequence=seq,
                    mode="flight",
                    author=user,
                    origin_airport_id=o,
                    destination_airport_id=d,
                )
                coords, _ = geodesic((po.x, po.y), (pd.x, pd.y))
                geom = MultiLineString(
                    *[LineString(part, srid=4326) for part in split_antimeridian(coords)],
                    srid=4326,
                )
                route = Route.objects.create(
                    leg=leg,
                    version=1,
                    geom=geom,
                    kind=Route.Kind.GREAT_CIRCLE,
                    produced_at=timezone.now(),
                    created_by=user,
                    length_m=1.0,
                )
                Leg.objects.filter(pk=leg.pk).update(current_route=route)
                legs += 1
        trips = TRIPS_US + TRIPS_EU + TRIPS_FLIGHT
        print(
            f"built {trips} trips, {legs} legs, {vertices} road vertices in "
            f"{time.monotonic() - started:.0f} s"
        )

        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE travel_app")
        with rls_context(user.pk):
            t = time.monotonic()
            result = refresh_owner(user.pk, force=True)
            full = time.monotonic() - t
            t = time.monotonic()
            again = refresh_owner(user.pk)
            noop = time.monotonic() - t
            ids = list(Leg.objects.filter(trip__owner=user).values_list("trip_id", flat=True))
            t = time.monotonic()
            stale = stale_owners(set(ids))
            check = time.monotonic() - t
            t = time.monotonic()
            from django.db.models import Min

            counts = {
                level: TerritoryVisit.objects.filter(
                    person=user.person, mode="through", level=level
                )
                .values("code")
                .annotate(first=Min("first_date"))
                .count()
                for level in ("country", "region", "county")
            }
            aggregate = time.monotonic() - t
        print(
            f"full recompute: {result.recomputed} trips, {result.rows} rows in {full:.1f} s "
            f"({full / max(1, legs) * 1000:.0f} ms per leg)"
        )
        print(f"refresh with nothing changed: {again.recomputed} recomputed in {noop:.2f} s")
        print(
            f"API stale check: {stale} in {check:.2f} s; aggregation {counts} in {aggregate:.2f} s"
        )
        transaction.set_rollback(True)


if __name__ == "__main__":
    main()
