"""Home-period detection at realistic size (work-order item 15, D-160).

SYNTHETIC: a throwaway user whose twelve years of history sit at offsets from public city
centres: about 193k points and 53k visits (the size of the real dev history), three homes, a
long stay, and a trip every five weeks or so.

Run in a lane or dev stack (owner role; never against real data, it only touches its own user):

    ./dev manage shell -c "from tests.scale.home_scale import main; main()"

prints generation time, detection time (cold and warm), peak Python allocations, the process's
peak RSS and the suggestions found, then deletes the user and its rows. Not collected by pytest.
"""

from __future__ import annotations

import datetime as dt
import random
import resource
import time
import tracemalloc
import uuid
from zoneinfo import ZoneInfo

EMAIL = "home-scale-test@example.invalid"
FIRST = dt.date(2014, 1, 1)
LAST = dt.date(2025, 12, 31)
CHICAGO = ZoneInfo("America/Chicago")
DENVER_TZ = ZoneInfo("America/Denver")


def _schedule():
    from tests.synth.homes import DENVER, KANSAS_CITY, WICHITA, near

    a, b, c = near(WICHITA, 800, 300), near(KANSAS_CITY, -600, 200), near(DENVER, 400, -900)
    stay = near(DENVER, -3000, 2500)

    def home_on(day: dt.date):
        if day < dt.date(2017, 7, 1):
            return a, CHICAGO
        if dt.date(2019, 4, 1) <= day <= dt.date(2019, 5, 15):
            return stay, DENVER_TZ
        if day < dt.date(2021, 3, 1):
            return b, CHICAGO
        return c, DENVER_TZ

    return home_on, (a, b, c, stay)


def generate(user) -> dict:
    from django.contrib.gis.geos import Point

    from tests.synth.homes import near
    from travel.history.models import LocationPoint, TimelineSegment

    rng = random.Random(15)  # noqa: S311 (synthetic data)
    home_on, _ = _schedule()
    points: list[LocationPoint] = []
    segments: list[TimelineSegment] = []
    counts = {"points": 0, "segments": 0}
    trip_left = 0
    trip_site = None

    def flush(force=False):
        if force or len(points) >= 20_000:
            LocationPoint.objects.bulk_create(points, batch_size=5000)
            counts["points"] += len(points)
            points.clear()
        if force or len(segments) >= 5000:
            TimelineSegment.objects.bulk_create(segments, batch_size=2000)
            counts["segments"] += len(segments)
            segments.clear()

    def visit(start, end, where, semantic=""):
        segments.append(
            TimelineSegment(
                owner=user,
                lineage_id=uuid.uuid4(),
                kind="visit",
                start_utc=start,
                end_utc=end,
                geom=Point(*where, srid=4326),
                semantic_type=semantic,
                data={"synthetic": True},
                fingerprint=uuid.uuid4().hex + uuid.uuid4().hex,
            )
        )

    seen: set = set()

    def point(when, where, source="google_raw"):
        key = (when, source)
        if key in seen:
            return
        seen.add(key)
        points.append(
            LocationPoint(
                owner=user,
                ts=when,
                geom=Point(*where, srid=4326),
                source=source,
                accuracy_m=rng.uniform(5, 60),
            )
        )

    day = FIRST
    while day <= LAST:
        home, zone = home_on(day)
        if trip_left == 0 and rng.random() < 1 / 35:
            trip_left = rng.randint(4, 9)
        if trip_left:
            trip_left -= 1
            if trip_site is None or rng.random() < 0.6:
                east, north = rng.uniform(-400_000, 400_000), rng.uniform(-300_000, 300_000)
                trip_site = near(home, east, north)
            sleep = trip_site
        else:
            trip_site = None
            sleep = home
        evening = dt.datetime.combine(day, dt.time(21), tzinfo=zone).astimezone(dt.UTC)
        if rng.random() < 0.7:  # Google recorded the night as a visit
            label = "INFERRED_HOME" if sleep == home else ""
            visit(evening, evening + dt.timedelta(hours=10), sleep, label)
        for k in range(rng.randint(3, 6)):  # a few night fixes
            when = evening + dt.timedelta(minutes=120 * k + rng.randint(0, 30))
            point(when, near(sleep, rng.uniform(-30, 30), rng.uniform(-30, 30)))
        morning = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(8), tzinfo=zone)
        morning = morning.astimezone(dt.UTC)
        t = morning
        for _ in range(11):  # daytime visits around town
            length = dt.timedelta(minutes=rng.randint(20, 50))
            where = near(sleep, rng.uniform(-8000, 8000), rng.uniform(-8000, 8000))
            visit(t, t + length, where)
            for _ in range(3):
                point(t + dt.timedelta(minutes=rng.randint(0, 40)), where)
            t += length + dt.timedelta(minutes=rng.randint(5, 20))
        for _ in range(6):
            when = morning + dt.timedelta(minutes=rng.randint(0, 720))
            point(when, near(sleep, 2000, 2000), "google_path")
        flush()
        day += dt.timedelta(days=1)
    flush(force=True)
    return counts


def cleanup() -> None:
    from django.db import connection

    from travel.accounts.models import User

    user = User.objects.filter(email=EMAIL).first()
    if user is None:
        return
    with connection.cursor() as cursor:
        for sql in [
            "DELETE FROM history_homeperiod WHERE managed_by_id = %s",
            "DELETE FROM history_locationpoint WHERE owner_id = %s",
            "DELETE FROM history_pointrollup WHERE owner_id = %s",
            "DELETE FROM history_timelinesegment WHERE owner_id = %s",
            "DELETE FROM history_detectionrun WHERE owner_id = %s",
            "DELETE FROM history_coveragereport WHERE owner_id = %s",
        ]:
            cursor.execute(sql, [user.pk])
    from travel.accounts.models import Person

    User.objects.filter(pk=user.pk).update(person=None)
    Person.objects.filter(created_by=user).delete()
    user.delete()


def main() -> None:
    from tests.factories import PersonFactory, UserFactory
    from travel.core.rls import rls_context
    from travel.history import home_periods
    from travel.history.models import HomePeriod

    cleanup()
    user = UserFactory(email=EMAIL)
    person = PersonFactory(created_by=user, display_name="Scale")
    user.person = person
    user.save(update_fields=["person"])
    try:
        t0 = time.monotonic()
        counts = generate(user)
        print(f"generated {counts} in {time.monotonic() - t0:.1f} s")
        rss0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        t0 = time.monotonic()
        with rls_context(user.pk):
            summary = home_periods.run(user.pk)
        cold = time.monotonic() - t0
        rss1 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        print(f"detection: {cold:.1f} s; peak RSS {rss0 / 1024:.0f} -> {rss1 / 1024:.0f} MiB")
        print(f"summary: {summary}")
        tracemalloc.start()
        t0 = time.monotonic()
        with rls_context(user.pk):
            again = home_periods.run(user.pk)
        warm = time.monotonic() - t0
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        print(f"second run (traced): {warm:.1f} s, peak Python allocations {peak / 2**20:.0f} MiB")
        print(f"second run: created {again['created']}, unchanged {again['unchanged']}")
        for p in HomePeriod.objects.filter(managed_by=user).order_by("valid_from"):
            precision = f"{p.from_precision}/{p.to_precision}"
            print(f"  {p.kind:9} {p.valid_from} .. {p.valid_to} {precision}")
    finally:
        cleanup()
