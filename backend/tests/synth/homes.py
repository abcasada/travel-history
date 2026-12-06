"""SYNTHETIC history for home-period detection (work-order item 15): someone who sleeps at a
schedule of sites. Sites are offsets from public city centres, never real homes.

`nights(schedule, zone)` gives point times and places: each night from 22:00 to 06:00 local at
that night's site (with a few metres of jitter), and daytime points at a spot 5 km away, so a
night window in the wrong zone would see the daytime spot."""

from __future__ import annotations

import datetime as dt
import random
from collections.abc import Iterable
from dataclasses import dataclass

WICHITA = (-97.3301, 37.6872)  # (lon, lat), public city centres
KANSAS_CITY = (-94.5786, 39.0997)
DENVER = (-104.9903, 39.7392)
TOKYO = (139.6917, 35.6895)


def near(centre: tuple[float, float], east_m: float = 0.0, north_m: float = 0.0):
    """A point `east_m`/`north_m` metres from `centre` (small offsets)."""
    import math

    lon, lat = centre
    return (
        lon + east_m / (111_320.0 * math.cos(math.radians(lat))),
        lat + north_m / 110_540.0,
    )


@dataclass(frozen=True)
class Stay:
    first: dt.date  # first night (the evening's date)
    last: dt.date  # last night
    site: tuple[float, float]


def nights(
    schedule: Iterable[Stay],
    zone: dt.tzinfo,
    *,
    every_min: int = 60,
    day_points: bool = True,
    seed: int = 7,
) -> list[tuple[dt.datetime, tuple[float, float]]]:
    """(UTC time, (lon, lat)) for every night of the schedule, in time order."""
    rng = random.Random(seed)  # noqa: S311 (synthetic jitter)
    out: list[tuple[dt.datetime, tuple[float, float]]] = []
    step = dt.timedelta(minutes=every_min)
    for stay in schedule:
        night = stay.first
        while night <= stay.last:
            # Step in UTC: aware arithmetic in a local zone is wall-clock arithmetic.
            t = dt.datetime.combine(night, dt.time(22), tzinfo=zone).astimezone(dt.UTC)
            end = dt.datetime.combine(night + dt.timedelta(days=1), dt.time(6), tzinfo=zone)
            while t <= end:
                jitter = near(stay.site, rng.uniform(-20, 20), rng.uniform(-20, 20))
                out.append((t, jitter))
                t += step
            if day_points:
                day = night + dt.timedelta(days=1)
                work = near(stay.site, 5000, 0)
                for hour in (10, 13, 16):
                    when = dt.datetime.combine(day, dt.time(hour), tzinfo=zone)
                    out.append((when.astimezone(dt.UTC), work))
            night += dt.timedelta(days=1)
    out.sort()
    return out


def days(first: dt.date, n: int) -> tuple[dt.date, dt.date]:
    return first, first + dt.timedelta(days=n - 1)
