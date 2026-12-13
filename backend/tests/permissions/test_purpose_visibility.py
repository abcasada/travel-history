"""Whose purposes a user may read (core migrations 0002 and 0005; delta review M-9, D-410):
their own, and those of trips they may view (`app.can_view_trip`). Another user's *candidate*
(a detected trip not yet confirmed) is its owner's private guess, so its purpose's name stays
private too, whatever the candidate's visibility. Checked as `travel_app` for every actor of
the synthetic family and through the API (the trip page, which is where a purpose is shown)."""

import pytest

from tests.factories import TripFactory
from tests.helpers import as_owner
from tests.permissions.test_matrix import sees
from tests.permissions.test_trips_api import API, as_actor, call
from travel.core.rls import set_context
from travel.trips.models import Purpose, Trip

pytestmark = pytest.mark.django_db

T, F = True, False


@pytest.fixture
def candidate(scenario):
    """Alice's family-visible candidate, the only trip with her purpose "Synthetic guess"."""
    f = scenario
    with as_owner():
        purpose = Purpose.objects.create(owner=f.alice, name="Synthetic guess")
        trip = TripFactory(
            owner=f.alice,
            purpose=purpose,
            visibility="family",
            status=Trip.Status.CANDIDATE,
            source=Trip.Source.DETECTED,
        )
    return trip, purpose


# actor -> (reads the purpose row as travel_app, trip page status)
EXPECTED = {
    "admin": (F, 404),
    "alice": (T, 200),
    "bob": (F, 404),
    "carol": (F, 404),
    "victor": (F, 404),
    "ivan": (F, 401),
    "anon": (F, 401),
}


@pytest.mark.parametrize("actor_name", sorted(EXPECTED))
def test_a_candidates_purpose_is_its_owners_alone_in_sql(scenario, candidate, actor_name):
    f = scenario
    _trip, purpose = candidate
    actor = getattr(f, actor_name, None)
    set_context(actor.pk if actor else None)
    assert sees(Purpose, purpose.pk) is EXPECTED[actor_name][0]


@pytest.mark.parametrize("actor_name", sorted(EXPECTED))
def test_a_candidates_purpose_is_its_owners_alone_in_the_api(
    client, scenario, candidate, actor_name
):
    f = scenario
    trip, purpose = candidate
    response = call(as_actor(client, f, actor_name), "GET", f"{API}/trips/{trip.pk}")
    assert response.status_code == EXPECTED[actor_name][1]
    if response.status_code == 200:
        assert response.json()["purpose"] == {"id": purpose.pk, "name": "Synthetic guess"}


@pytest.mark.parametrize("actor_name", ["admin", "bob", "carol", "victor"])
def test_once_confirmed_the_purpose_follows_the_trip(scenario, candidate, actor_name):
    """The family trip's audience reads its purpose, as before."""
    f = scenario
    trip, purpose = candidate
    with as_owner():
        Trip.objects.filter(pk=trip.pk).update(status=Trip.Status.CONFIRMED)
    set_context(getattr(f, actor_name).pk)
    assert sees(Purpose, purpose.pk)
