"""Trip detection at realistic size (work-order item 18, D-200).

SYNTHETIC: a throwaway user whose twelve years of history sit at offsets from public city
centres: about 190k points and 52k Timeline segments (visits and drives; the size of the real
dev history), three confirmed homes and a long stay, an overnight trip every five weeks or so
and a day trip every three weeks.

Run in a lane or dev stack (owner role; never against real data, it only touches its own user):

    ./dev manage shell -c "from tests.scale.trip_scale import main; main()"

prints generation time, the first (cold) run's time and peak RSS, a second run's time and peak
Python allocations (traced), the summaries, then deletes the user and its rows. Not collected by
pytest.
"""

from __future__ import annotations

import datetime as dt
import random
import resource
import time
import tracemalloc
import uuid
from zoneinfo import ZoneInfo

EMAIL = "trip-scale-test@example.invalid"
FIRST = dt.date(2014, 1, 1)
LAST = dt.date(2025, 12, 31)
CHICAGO = ZoneInfo("America/Chicago")
DENVER_TZ = ZoneInfo("America/Denver")


def _homes():
    from tests.synth.homes import DENVER, KANSAS_CITY, WICHITA, near

    a, b, c = near(WICHITA, 800, 300), near(KANSAS_CITY, -600, 200), near(DENVER, 400, -900)
    stay = near(DENVER, -3000, 2500)
    periods = [
        (a, dt.date(2014, 1, 1), dt.date(2017, 6, 30), "home"),
        (b, dt.date(2017, 7, 1), dt.date(2021, 2, 28), "home"),
        (c, dt.date(2021, 3, 1), None, "home"),
        (stay, dt.date(2019, 4, 1), dt.date(2019, 5, 15), "long_stay"),
    ]

    def home_on(day: dt.date):
        if dt.date(2019, 4, 1) <= day <= dt.date(2019, 5, 15):
            return stay, DENVER_TZ
        if day < dt.date(2017, 7, 1):
            return a, CHICAGO
        if day < dt.date(2021, 3, 1):
            return b, CHICAGO
        return c, DENVER_TZ

    return home_on, periods


def generate(user) -> dict:
    from django.contrib.gis.geos import LineString, Point

    from tests.synth.homes import near
    from travel.history.models import HomePeriod, LocationPoint, TimelineSegment

    rng = random.Random(18)  # noqa: S311 (synthetic data)
    home_on, periods = _homes()
    for where, valid_from, valid_to, kind in periods:
        HomePeriod.objects.create(
            person_id=user.person_id,
            managed_by=user,
            point=Point(*where, srid=4326),
            valid_from=valid_from,
            valid_to=valid_to,
            kind=kind,
            status="confirmed",
            source="manual",
            overlap_allowed=kind == "long_stay",
        )
    points: list[LocationPoint] = []
    segments: list[TimelineSegment] = []
    counts = {"points": 0, "segments": 0, "overnight_trips": 0, "day_trips": 0}
    seen: set = set()

    def flush(force=False):
        if force or len(points) >= 20_000:
            LocationPoint.objects.bulk_create(points, batch_size=5000)
            counts["points"] += len(points)
            points.clear()
        if force or len(segments) >= 5000:
            TimelineSegment.objects.bulk_create(segments, batch_size=2000)
            counts["segments"] += len(segments)
            segments.clear()

    def segment(kind, start, end, geom, activity=""):
        segments.append(
            TimelineSegment(
                owner=user,
                lineage_id=uuid.uuid4(),
                kind=kind,
                start_utc=start,
                end_utc=end,
                geom=geom,
                activity_type=activity,
                place_id=f"synthetic-{rng.randrange(10**9)}" if kind == "visit" else "",
                data={"synthetic": True},
                fingerprint=uuid.uuid4().hex + uuid.uuid4().hex,
            )
        )

    def point(when, where, source="google_raw"):
        if (when, source) in seen:
            return
        seen.add((when, source))
        points.append(
            LocationPoint(
                owner=user,
                ts=when,
                geom=Point(*where, srid=4326),
                source=source,
                accuracy_m=rng.uniform(5, 60),
            )
        )

    def visit(start, end, where, fixes=5):
        segment("visit", start, end, Point(*where, srid=4326))
        for _ in range(fixes):
            span = max(1, int((end - start).total_seconds()))
            point(start + dt.timedelta(seconds=rng.randrange(span)), where)

    def drive(start, end, a, b):
        segment("activity", start, end, LineString(a, b, srid=4326), "IN_PASSENGER_VEHICLE")
        steps = int((end - start).total_seconds() // 300)
        for k in range(1, steps):
            f = k / steps
            where = (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
            point(start + dt.timedelta(minutes=5 * k), where, "google_path")

    def around(t, base, n):
        """n visits around `base` joined by short drives; returns the time after them."""
        here = base
        for _ in range(n):
            where = near(base, rng.uniform(-8000, 8000), rng.uniform(-8000, 8000))
            leave = t + dt.timedelta(minutes=rng.randint(10, 25))
            drive(t, leave, here, where)
            length = dt.timedelta(minutes=rng.randint(30, 70))
            visit(leave, leave + length, where)
            here, t = where, leave + length
        back = t + dt.timedelta(minutes=rng.randint(10, 25))
        drive(t, back, here, base)
        return back

    day = FIRST
    trip_left = 0
    site = None
    while day <= LAST:
        home, zone = home_on(day)
        morning = dt.datetime.combine(day, dt.time(8), tzinfo=zone).astimezone(dt.UTC)
        evening = dt.datetime.combine(day, dt.time(21), tzinfo=zone).astimezone(dt.UTC)
        if trip_left == 0 and rng.random() < 1 / 35:
            trip_left = rng.randint(4, 9)
            site = near(home, rng.uniform(-400_000, 400_000), rng.uniform(-300_000, 300_000))
            counts["overnight_trips"] += 1
            arrive = morning + dt.timedelta(hours=rng.uniform(2.5, 6))
            drive(morning, arrive, home, site)
            t = around(arrive, site, 3)
            visit(t, evening, site, 2)
        elif trip_left:
            trip_left -= 1
            if trip_left == 0:
                arrive = morning + dt.timedelta(hours=rng.uniform(2.5, 6))
                drive(morning, arrive, site, home)
                t = around(arrive, home, 3)
                visit(t, evening, home, 2)
            else:
                t = around(morning, site, 5)
                visit(t, evening, site, 2)
        elif rng.random() < 1 / 21:
            counts["day_trips"] += 1
            far = near(home, rng.uniform(-150_000, 150_000), rng.choice([-1, 1]) * 110_000)
            arrive = morning + dt.timedelta(hours=1.5)
            drive(morning, arrive, home, far)
            visit(arrive, arrive + dt.timedelta(hours=3.5), far)
            back = arrive + dt.timedelta(hours=5)
            drive(arrive + dt.timedelta(hours=3.5), back, far, home)
            visit(back, evening, home, 2)
        else:
            t = around(morning, home, 5)
            visit(t, evening, home, 2)
        sleep = site if trip_left else home
        night_end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(8), tzinfo=zone)
        night_end = night_end.astimezone(dt.UTC)
        visit(evening, night_end, sleep, 0)
        for k in range(rng.randint(6, 10)):  # a few night fixes
            when = evening + dt.timedelta(minutes=60 * k + rng.randint(0, 30))
            point(when, near(sleep, rng.uniform(-30, 30), rng.uniform(-30, 30)))
        flush()
        day += dt.timedelta(days=1)
    flush(force=True)
    return counts


def cleanup() -> None:
    from django.db import connection

    from travel.accounts.models import Person, User

    user = User.objects.filter(email=EMAIL).first()
    if user is None:
        return
    with connection.cursor() as cursor:
        for sql in [
            "DELETE FROM trips_trip WHERE owner_id = %s",
            "DELETE FROM trips_place WHERE owner_id = %s",
            "DELETE FROM trips_rejectedcandidate WHERE owner_id = %s",
            "DELETE FROM history_homeperiod WHERE managed_by_id = %s",
            "DELETE FROM history_locationpoint WHERE owner_id = %s",
            "DELETE FROM history_pointrollup WHERE owner_id = %s",
            "DELETE FROM history_timelinesegment WHERE owner_id = %s",
            "DELETE FROM history_detectionrun WHERE owner_id = %s",
        ]:
            cursor.execute(sql, [user.pk])
    User.objects.filter(pk=user.pk).update(person=None)
    Person.objects.filter(created_by=user).delete()
    user.delete()


def main() -> None:
    from tests.factories import PersonFactory, UserFactory
    from travel.core.rls import rls_context
    from travel.trips import detected
    from travel.trips.models import Leg, Stop, Trip

    cleanup()
    user = UserFactory(email=EMAIL)
    user.person = PersonFactory(created_by=user, display_name="Scale")
    user.save(update_fields=["person"])
    try:
        t0 = time.monotonic()
        counts = generate(user)
        print(f"generated {counts} in {time.monotonic() - t0:.1f} s")
        rss0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        t0 = time.monotonic()
        with rls_context(user.pk):
            first = detected.run(user.pk)
        cold = time.monotonic() - t0
        rss1 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        print(f"first run: {cold:.1f} s; peak RSS {rss0 / 1024:.0f} -> {rss1 / 1024:.0f} MiB")
        print(f"  {first}")
        t0 = time.monotonic()
        with rls_context(user.pk):
            detected.run(user.pk)
        print(f"second run: {time.monotonic() - t0:.1f} s")
        tracemalloc.start()
        t0 = time.monotonic()
        with rls_context(user.pk):
            again = detected.run(user.pk)
        warm = time.monotonic() - t0
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        print(f"third run (traced): {warm:.1f} s, peak Python allocations {peak / 2**20:.0f} MiB")
        print(f"  {again}")
        t0 = time.monotonic()
        with rls_context(user.pk):
            ranged = detected.run(user.pk, dt.date(2020, 6, 1), dt.date(2020, 6, 30))
        print(f"a 30-day range run: {time.monotonic() - t0:.1f} s; {ranged}")
        trips = Trip.objects.filter(owner=user)
        print(
            f"candidates {trips.count()}, legs {Leg.objects.filter(trip__owner=user).count()},"
            f" stops {Stop.objects.filter(trip__owner=user).count()}"
        )
    finally:
        cleanup()
