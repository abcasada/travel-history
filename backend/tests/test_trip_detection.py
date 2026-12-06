"""Trip auto-detection (trip-detection.md §11, work-order item 18, D-200) on SYNTHETIC
histories: overnight trips, day trips, legs and stops, flights, home moves, and what a re-run
may and may not change (rules 5-7)."""

import datetime as dt

import pytest

from tests.factories import user_with_person
from tests.helpers import as_owner
from tests.synth.trips import (
    Story,
    confirmed_home,
    home_days,
    overnight_trip,
)
from travel.core.rls import rls_context
from travel.trips import detected
from travel.trips.models import Leg, Stop, Trip, TripDetection

pytestmark = pytest.mark.django_db


@pytest.fixture
def user(db):
    with as_owner():
        return user_with_person(display_name="Synthetic traveller")


def run(user, first=None, last=None):
    with rls_context(user.pk):
        return detected.run(user.pk, first, last)


def candidates(user):
    with rls_context(user.pk):
        return list(
            Trip.objects.filter(owner=user, status="candidate").order_by("start_date", "pk")
        )


def test_an_overnight_trip_becomes_one_private_candidate(user):
    confirmed_home(user)
    story = Story(user)
    home_days(story, 1, 2)
    overnight_trip(story, 3)
    home_days(story, 5, 6)
    story.save()
    summary = run(user)
    assert summary["created"] == 1, summary
    (trip,) = candidates(user)
    with rls_context(user.pk):
        assert trip.source == "detected" and trip.visibility == "private"
        assert (trip.start_date, trip.end_date) == (dt.date(2025, 3, 3), dt.date(2025, 3, 4))
        legs = list(Leg.objects.filter(trip=trip).order_by("sequence"))
        stops = list(Stop.objects.filter(trip=trip).order_by("arrive_utc"))
        det = TripDetection.objects.get(trip=trip)
        print([(g.mode, g.start_utc, g.end_utc) for g in legs])
        print([(s.kind, s.arrive_utc, s.depart_utc) for s in stops])
        print(det.evidence)
    assert det.kind == "overnight" and det.evidence["nights_away"] == 1
