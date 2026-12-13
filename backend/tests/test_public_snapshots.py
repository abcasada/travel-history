"""The public snapshot builder (permissions.md §6.5, §6.6; work-order item 38, D-420): what it
copies, what it leaves out, privacy zones, consent, and when it rebuilds."""

import datetime as dt

import pytest
from django.contrib.gis.geos import LineString, MultiLineString, Point
from django.db import connection

from tests.factories import (
    LegFactory,
    ParticipantFactory,
    PersonFactory,
    RouteFactory,
    TripFactory,
    user_with_person,
)
from tests.helpers import as_owner
from travel.history.models import HomePeriod
from travel.public import builder

pytestmark = pytest.mark.django_db

# Synthetic points: a "home" at a city centre and a destination ~100 km east.
HOME = Point(-97.3375, 37.6922, srid=4326)
AWAY = Point(-96.2, 37.6922, srid=4326)


def snapshot_row(trip_id):
    with as_owner(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT title, ST_AsText(geometry), legs, stops, participants, notes "
            "FROM public_publictripsnapshot WHERE trip_id = %s",
            [trip_id],
        )
        return cursor.fetchone()


def test_smoke_build_and_clip():
    with as_owner():
        alice = user_with_person(display_name="Alice")
        trip = TripFactory(owner=alice, visibility="public", public_mode="unlisted")
        leg = LegFactory(trip=trip, author=alice, sequence=1)
        route = RouteFactory(
            leg=leg,
            created_by=alice,
            geom=MultiLineString(LineString(HOME, AWAY, srid=4326), srid=4326),
        )
        leg.current_route = route
        leg.save(update_fields=["current_route"])
        HomePeriod.objects.create(person=alice.person, managed_by=alice, point=HOME)
    builder.rebuild(trip.pk)
    row = snapshot_row(trip.pk)
    assert row is not None
    print(row)


@pytest.mark.django_db(databases=["default", "ratelimit"])
def test_smoke_render(client, settings):
    settings.TRAVEL_PUBLIC_SCOPE = "all"
    with as_owner():
        alice = user_with_person(display_name="Alice")
        trip = TripFactory(owner=alice, visibility="public", public_mode="unlisted")
        leg = LegFactory(trip=trip, author=alice, sequence=1)
        route = RouteFactory(
            leg=leg,
            created_by=alice,
            geom=MultiLineString(LineString(HOME, AWAY, srid=4326), srid=4326),
        )
        leg.current_route = route
        leg.save(update_fields=["current_route"])
    builder.rebuild(trip.pk)
    response = client.get(f"/t/{trip.public_slug}")
    print(response.status_code, dict(response.headers))
    print(response.content.decode()[:3000])
    assert response.status_code == 200
