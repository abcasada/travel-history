"""The Admin's direct owner change (work-order item 47, D-500; permissions.md §6.3 row "Trip
owner: change directly"): `POST /transfers/reassign`, `GET /transfers/reassign/owners`, the SQL
functions as `travel_app`, and the server command `reassign_trips`, on the synthetic family.

- Who: the Admin only, on a confirmed trip they can see; everyone else offers (item 35).
- To whom: an active Admin or Member (the Admin themself too); never a Viewer or an inactive
  account.
- What: what an accepted transfer does (purpose by name, detection evidence dropped and
  remembered, a pending offer withdrawn), audited; the public reset is in test_public_snapshots.
"""

import datetime as dt
import io

import pytest
from django.core.management import CommandError, call_command
from django.db import connection, transaction
from django.utils import timezone

from tests.factories import ParticipantFactory, TripFactory
from tests.helpers import as_owner
from tests.permissions.test_matrix import _rolled_back
from tests.permissions.test_trips_api import ACTORS, API, as_actor, call
from travel.accounts.models import AuditLog
from travel.core import policy
from travel.core.rls import set_context
from travel.trips.models import (
    Purpose,
    RejectedCandidate,
    TransferOffer,
    Trip,
    TripDetection,
)

pytestmark = pytest.mark.django_db


def _reassign(client, trips, to_user):
    body = {"trips": list(trips), "to_user": to_user}
    return call(client, "POST", f"{API}/transfers/reassign", body)


def _owner_of(trip_id):
    with as_owner():
        return Trip.objects.get(pk=trip_id).owner_id


def _sql(sql, params):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchone()[0]


# --- Who may ------------------------------------------------------------------------------------

# alice's trip -> POST /transfers/reassign to carol, per actor: the Admin sees the family and
# public trips (not the participants or private ones); anyone else is refused before any trip
# is looked up, so a 403 says nothing about which trips exist.
REASSIGN_ALICES_TRIP = {
    "family": (200, 403, 403, 403, 403, 401, 401),
    "public": (200, 403, 403, 403, 403, 401, 401),
    "participants": (404, 403, 403, 403, 403, 401, 401),
    "private": (404, 403, 403, 403, 403, 401, 401),
}


@pytest.mark.parametrize("vis", list(REASSIGN_ALICES_TRIP))
@pytest.mark.parametrize("actor", ACTORS)
def test_reassign_alices_trip_per_actor(client, scenario, vis, actor):
    f = scenario
    expected = REASSIGN_ALICES_TRIP[vis][ACTORS.index(actor)]
    as_actor(client, f, actor)
    response = _reassign(client, [f.trips[vis].pk], f.carol.pk)
    assert response.status_code == expected, response.content[:300]
    assert _owner_of(f.trips[vis].pk) == (f.carol.pk if expected == 200 else f.alice.pk)


@pytest.mark.parametrize("actor", ACTORS)
def test_only_the_admin_lists_who_may_own(client, scenario, actor):
    f = scenario
    as_actor(client, f, actor)
    response = call(client, "GET", f"{API}/transfers/reassign/owners")
    expected = {"admin": 200, "ivan": 401, "anon": 401}.get(actor, 403)
    assert response.status_code == expected
    if expected == 200:
        rows = {r["id"]: r for r in response.json()}
        # Active Admins and Members, the Admin included; no Viewer, no deactivated account.
        assert set(rows) == {f.admin.pk, f.alice.pk, f.bob.pk, f.carol.pk}
        assert rows[f.admin.pk]["is_me"] and rows[f.admin.pk]["role"] == "admin"


@pytest.mark.parametrize(
    ("recipient", "status"),
    [("victor", 422), ("ivan", 422), ("carol", 200), ("admin", 200), ("alice", 200)],
)
def test_who_can_be_given_trips(client, scenario, recipient, status):
    f = scenario
    as_actor(client, f, "admin")
    response = _reassign(client, [f.trips["family"].pk], getattr(f, recipient).pk)
    assert response.status_code == status, response.content[:300]
    if recipient == "alice":
        # Already hers: nothing changes, and nothing is audited.
        assert response.json()["trips"] == []
        assert response.json()["unchanged"] == [f.trips["family"].pk]
        with as_owner():
            assert not AuditLog.objects.filter(action="trip_reassign").exists()


def test_an_unknown_recipient_and_a_candidate(client, scenario):
    f = scenario
    as_actor(client, f, "admin")
    assert _reassign(client, [f.trips["family"].pk], 999999).status_code == 422
    with as_owner():
        candidate = TripFactory(owner=f.admin, status="candidate", visibility="private")
    assert _reassign(client, [candidate.pk], f.carol.pk).status_code == 422
    assert _owner_of(candidate.pk) == f.admin.pk


def test_all_or_nothing(client, scenario):
    """One trip the Admin can't see stops the whole batch (404) and nothing moves."""
    f = scenario
    as_actor(client, f, "admin")
    ids = [f.trips["family"].pk, f.trips["public"].pk, f.trips["private"].pk]
    assert _reassign(client, ids, f.carol.pk).status_code == 404
    assert {_owner_of(i) for i in ids} == {f.alice.pk}
    response = _reassign(client, [*ids[:2], f.admin_private_trip.pk], f.carol.pk)
    assert response.status_code == 200, response.content[:300]
    assert sorted(response.json()["trips"]) == sorted([*ids[:2], f.admin_private_trip.pk])
    assert response.json()["to_user"] == {"id": f.carol.pk, "display_name": "Carol"}


# --- What it does ------------------------------------------------------------------------------


def test_reassign_does_what_an_accept_does(client, scenario):
    f = scenario
    trip = f.trips["family"]
    with as_owner():
        trip.purpose = f.alice_purpose
        trip.save(update_fields=["purpose"])
        TripDetection.objects.create(
            trip=trip,
            owner=f.alice,
            kind="overnight",
            fingerprint="e" * 64,
            time_range=(timezone.now() - dt.timedelta(days=3), timezone.now()),
            content_hash="c" * 64,
            source_hash="s" * 64,
        )
        offer = TransferOffer.objects.create(
            from_user=f.alice,
            to_user=f.bob,
            kind="trip",
            object_id=trip.pk,
            batch="00000000-0000-0000-0000-000000000047",
            summary={"title": "Synthetic"},
            expires_at=timezone.now() + dt.timedelta(days=30),
        )
    as_actor(client, f, "admin")
    response = _reassign(client, [trip.pk], f.carol.pk)
    assert response.status_code == 200, response.content[:300]
    assert response.json()["offers_withdrawn"] == [offer.pk]
    with as_owner():
        trip.refresh_from_db()
        assert trip.owner_id == f.carol.pk
        assert trip.purpose.owner_id == f.carol.pk and trip.purpose.name == "Vacation"
        assert Purpose.objects.filter(owner=f.alice, name="Vacation").exists()
        assert not TripDetection.objects.filter(trip=trip).exists()
        assert RejectedCandidate.objects.filter(owner=f.alice, fingerprint="e" * 64).exists()
        assert TransferOffer.objects.get(pk=offer.pk).status == "withdrawn"
        audit = AuditLog.objects.get(action="trip_reassign")
        assert audit.actor_id == f.admin.pk
        assert audit.details["via"] == "app"
        assert audit.details["trips"] == [trip.pk]
        assert audit.details["from_users"] == {str(trip.pk): f.alice.pk}
        assert audit.details["to_user"] == f.carol.pk
    # Carol edits it now; alice (not on it, but it's family-shared) still reads it.
    set_context(f.carol.pk)
    assert policy.trip_access(f.carol, Trip.objects.get(pk=trip.pk))["edit"]
    set_context(f.alice.pk)
    seen = Trip.objects.get(pk=trip.pk)
    assert not policy.trip_access(f.alice, seen)["edit"]


def test_the_access_block_offers_it_to_the_admin_only(scenario):
    f = scenario
    trip = f.trips["family"]
    for actor in ("admin", "alice", "bob", "carol", "victor"):
        user = getattr(f, actor)
        set_context(user.pk)
        assert policy.trip_access(user, Trip.objects.get(pk=trip.pk))["reassign"] is (
            actor == "admin"
        )


# --- SQL, as travel_app ----------------------------------------------------------------------


@pytest.mark.parametrize("actor", ACTORS)
def test_the_core_is_closed_to_every_app_caller(scenario, actor):
    """`app.reassign_trips_core` runs only as the owner role: not even the Admin calls it."""
    f = scenario
    user = getattr(f, actor)
    set_context(user.pk if user else None)
    result = _rolled_back(
        lambda: _sql(
            "SELECT app.reassign_trips_core(%s, %s, %s, 'app')",
            [[f.trips["family"].pk], f.carol.pk, user.pk if user else None],
        )
    )
    assert result is False
    assert _owner_of(f.trips["family"].pk) == f.alice.pk


@pytest.mark.parametrize("vis", ["private", "participants"])
def test_the_function_refuses_trips_the_admin_cant_see(scenario, vis):
    f = scenario
    set_context(f.admin.pk)
    result = _rolled_back(
        lambda: _sql("SELECT app.reassign_trips(%s, %s)", [[f.trips[vis].pk], f.carol.pk])
    )
    assert result is False


def test_the_function_refuses_a_viewer_recipient(scenario):
    f = scenario
    set_context(f.admin.pk)
    result = _rolled_back(
        lambda: _sql("SELECT app.reassign_trips(%s, %s)", [[f.trips["family"].pk], f.victor.pk])
    )
    assert result is False


def test_can_own_trips_tells_only_the_admin_a_role(scenario):
    """Roles are private (D-76): for anyone but the Admin the check sees only their own row."""
    f = scenario
    set_context(f.carol.pk)
    assert _sql("SELECT app.can_own_trips(%s)", [f.alice.pk]) is False
    assert _sql("SELECT app.can_own_trips(%s)", [f.carol.pk]) is True
    set_context(f.admin.pk)
    assert _sql("SELECT app.can_own_trips(%s)", [f.alice.pk]) is True
    assert _sql("SELECT app.can_own_trips(%s)", [f.victor.pk]) is False


def test_the_owner_change_stays_closed_to_plain_updates_even_for_the_admin(scenario):
    f = scenario
    set_context(f.admin.pk)
    assert (
        _rolled_back(
            lambda: Trip.objects.filter(pk=f.trips["family"].pk).update(owner_id=f.carol.pk)
        )
        is False
    )


# --- The server command ----------------------------------------------------------------------


def _command(*args):
    out = io.StringIO()
    with as_owner():
        call_command("reassign_trips", *args, stdout=out)
    return out.getvalue()


def test_the_command_is_a_dry_run_by_default(scenario):
    f = scenario
    out = _command("--to", f.carol.email, "--owner", str(f.alice.pk))
    assert "4 trip(s) would move" in out and "dry run" in out
    assert {_owner_of(t.pk) for t in f.trips.values()} == {f.alice.pk}


def test_the_command_moves_what_its_filters_choose(scenario):
    f = scenario
    with as_owner():
        Trip.objects.filter(pk=f.trips["private"].pk).update(start_date=dt.date(1990, 6, 1))
        Trip.objects.filter(pk=f.trips["participants"].pk).update(start_date=dt.date(2010, 6, 1))
        ParticipantFactory(trip=f.trips["private"], person=f.kid, added_by=f.alice)
    out = _command(
        "--to", str(f.carol.pk), "--participant", str(f.bob.person.pk),
        "--before", "2000-01-01", "--execute",
    )  # fmt: skip
    assert "moved 1 trip(s)" in out
    assert _owner_of(f.trips["private"].pk) == f.carol.pk
    assert _owner_of(f.trips["participants"].pk) == f.alice.pk
    _command("--to", str(f.carol.pk), "--participant", str(f.kid.pk), "--execute")
    # The kid is on the family trip and (now) on the private one.
    assert _owner_of(f.trips["family"].pk) == f.carol.pk
    with as_owner():
        audits = list(AuditLog.objects.filter(action="trip_reassign").order_by("pk"))
    assert [a.actor_id for a in audits] == [None, None]
    assert audits[0].details["via"] == "command"
    # The private trip, already carol's, is listed but left out of the change.
    assert audits[1].details["trips"] == [f.trips["family"].pk]
    out = _command("--to", str(f.carol.pk), "--after", "2010-01-01", "--trip", "999999")
    assert "0 trip(s) would move" in out and "nothing to do" in out


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--to", "CAROL"], "choose trips"),
        (["--to", "nobody@example.test", "--trip", "1"], "no account"),
        (["--to", "VICTOR", "--trip", "1"], "can't own trips"),
        (["--to", "CAROL", "--before", "1999-13-01"], "not a date"),
    ],
)
def test_the_command_refuses(scenario, args, message):
    f = scenario
    names = {"VICTOR": f.victor.email, "CAROL": str(f.carol.pk)}
    args = [names.get(a, a) for a in args]
    with pytest.raises((CommandError, SystemExit)) as err:
        _command(*args)
    if isinstance(err.value, CommandError):
        assert message in str(err.value)


def test_the_command_runs_only_as_the_owner_role(scenario):
    f = scenario
    set_context(f.admin.pk)
    with pytest.raises(CommandError, match="owner role"):
        call_command("reassign_trips", "--to", str(f.carol.pk), "--trip", "1", stdout=io.StringIO())
