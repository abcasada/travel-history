"""SYNTHETIC location history for trip detection (work-order item 18): someone who lives at a
point near a public city centre and goes on trips. Coordinates are offsets from public city
centres, never anyone's real places.

`Story` collects stays (a Timeline visit and/or points at one place) and moves (a Timeline
activity and/or points along a straight line) and writes them as the owner role."""

from __future__ import annotations

import datetime as dt
import math
import uuid
from dataclasses import dataclass, field

from django.contrib.gis.geos import LineString, Point

from tests.helpers import as_owner

CENTRAL = dt.timezone(dt.timedelta(hours=-6))  # fixed offset: enough for synthetic data

WICHITA = (-97.3301, 37.6872)  # (lon, lat), public city centres
SALINA = (-97.6114, 38.8403)
KANSAS_CITY = (-94.5786, 39.0997)
TOPEKA = (-95.6890, 39.0473)
DENVER = (-104.9903, 39.7392)
MCI = (-94.7139, 39.2976)  # public airports
DEN = (-104.6737, 39.8617)
HOME = (-97.3201, 37.6950)  # a synthetic home ~1 km from Wichita's centre
NEW_HOME = (-95.6790, 39.0550)  # ... and one near Topeka


def at(day: int, hour: float, month: int = 3, year: int = 2025) -> dt.datetime:
    """A local (UTC-6) moment in March 2025."""
    whole = int(hour)
    return dt.datetime(year, month, day, whole, round((hour - whole) * 60), tzinfo=CENTRAL)


def offset(where: tuple[float, float], east_m: float, north_m: float) -> tuple[float, float]:
    lon, lat = where
    return (
        lon + east_m / (111_320.0 * math.cos(math.radians(lat))),
        lat + north_m / 110_540.0,
    )


@dataclass
class Story:
    user: object
    points: list[tuple[dt.datetime, tuple[float, float]]] = field(default_factory=list)
    segments: list[dict] = field(default_factory=list)

    def stay(
        self,
        start: dt.datetime,
        end: dt.datetime,
        where: tuple[float, float],
        *,
        visit: bool = True,
        every_min: int = 30,
        place_id: str = "",
        semantic: str = "",
    ) -> Story:
        if visit:
            self.segments.append(
                {
                    "kind": "visit",
                    "start": start,
                    "end": end,
                    "geom": Point(*where, srid=4326),
                    "place_id": place_id,
                    "semantic_type": semantic,
                }
            )
        if every_min:
            t = start
            k = 0
            while t <= end:
                jitter = offset(where, 8 * math.sin(k), 8 * math.cos(k))
                self.points.append((t, jitter))
                t += dt.timedelta(minutes=every_min)
                k += 1
        return self

    def move(
        self,
        start: dt.datetime,
        end: dt.datetime,
        a: tuple[float, float],
        b: tuple[float, float],
        *,
        activity: str | None = "IN_PASSENGER_VEHICLE",
        every_min: int = 5,
    ) -> Story:
        if activity is not None:
            self.segments.append(
                {
                    "kind": "activity",
                    "start": start,
                    "end": end,
                    "geom": LineString(a, b, srid=4326),
                    "activity_type": activity,
                }
            )
        if every_min:
            seconds = (end - start).total_seconds()
            steps = max(1, int(seconds // (every_min * 60)))
            for k in range(1, steps):
                f = k / steps
                self.points.append(
                    (
                        start + dt.timedelta(seconds=seconds * f),
                        (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f),
                    )
                )
        return self

    def save(self, *, batch=None, source: str = "google_raw") -> Story:
        from travel.history.models import LocationPoint, TimelineSegment

        seen = set()
        rows = []
        for when, (lon, lat) in sorted(self.points):
            key = when.astimezone(dt.UTC)
            if key in seen:
                continue
            seen.add(key)
            rows.append(
                LocationPoint(
                    owner=self.user,
                    ts=when,
                    geom=Point(lon, lat, srid=4326),
                    source=source,
                    accuracy_m=10,
                    import_batch=batch,
                )
            )
        segments = [
            TimelineSegment(
                owner=self.user,
                lineage_id=uuid.uuid4(),
                kind=s["kind"],
                start_utc=s["start"],
                end_utc=s["end"],
                geom=s["geom"],
                place_id=s.get("place_id", ""),
                semantic_type=s.get("semantic_type", ""),
                activity_type=s.get("activity_type", ""),
                data={"synthetic": True},
                fingerprint=uuid.uuid4().hex * 2,
                import_batch=batch,
            )
            for s in self.segments
        ]
        with as_owner():
            LocationPoint.objects.bulk_create(rows, batch_size=2000)
            TimelineSegment.objects.bulk_create(segments, batch_size=500)
        self.points, self.segments = [], []
        return self


def confirmed_home(user, where=HOME, valid_from=dt.date(2024, 1, 1), valid_to=None, **kw):
    from travel.history.models import HomePeriod

    with as_owner():
        return HomePeriod.objects.create(
            person_id=user.person_id,
            managed_by=user,
            point=Point(*where, srid=4326),
            valid_from=valid_from,
            valid_to=valid_to,
            status=kw.pop("status", HomePeriod.Status.CONFIRMED),
            kind=kw.pop("kind", HomePeriod.Kind.HOME),
            source=kw.pop("source", HomePeriod.Source.MANUAL),
            **kw,
        )


def home_days(story: Story, first: int, last: int, where=HOME, month: int = 3) -> Story:
    """Whole days at home (a visit per day and points every 30 minutes)."""
    for day in range(first, last + 1):
        story.stay(at(day, 0, month), at(day, 23.99, month), where, place_id="home-synthetic")
    return story


def overnight_trip(story: Story, day: int = 3) -> Story:
    """Home until 08:00 on `day`, drive to Kansas City (museum, then a hotel night), drive
    back the next day, home from noon."""
    story.stay(at(day, 0), at(day, 8), HOME, place_id="home-synthetic")
    story.move(at(day, 8), at(day, 11), HOME, KANSAS_CITY)
    story.stay(at(day, 11), at(day, 13.5), offset(KANSAS_CITY, 500, 300), place_id="museum")
    story.move(
        at(day, 13.5),
        at(day, 14),
        offset(KANSAS_CITY, 500, 300),
        KANSAS_CITY,
        activity="WALKING",
        every_min=2,
    )
    story.stay(at(day, 14), at(day + 1, 9), KANSAS_CITY, place_id="hotel")
    story.move(at(day + 1, 9), at(day + 1, 12), KANSAS_CITY, HOME)
    story.stay(at(day + 1, 12), at(day + 1, 23.99), HOME, place_id="home-synthetic")
    return story
