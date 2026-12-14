"""Transfers (work-order item 35, D-360; permissions.md §6.3 rows "Transfer offers"): offering
trips and vehicles, accepting, declining, withdrawing and expiry, for every actor of the
synthetic family, through the API and as `travel_app` in SQL.

- Offer: a trip's owner (any active role: a Viewer hands on the trips frozen since D-300), a
  vehicle's managing user; never someone else's trip, not even the Admin.
- Receive: active Admins and Members other than the offerer; Viewers can't.
- The SQL functions check the caller themselves; offers can't be inserted, deleted or accepted
  directly; each offer is readable by its two accounts only.
"""

import datetime as dt
import json

import pytest
from django.core import mail
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from tests.factories import LegFactory, ParticipantFactory, RouteFactory, TripFactory
from tests.helpers import as_owner
from tests.permissions.test_matrix import _rolled_back
from tests.permissions.test_trips_api import ACTORS, API, as_actor, call
from travel.accounts.models import AuditLog
from travel.core import policy
from travel.core.rls import set_context
from travel.trips import transfers
from travel.trips.models import (
    Purpose,
    RejectedCandidate,
    Route,
    TransferOffer,
    Trip,
    TripDetection,
    TripNote,
    TripParticipant,
)
from travel.vehicles.models import Vehicle, VehicleOwnership

pytestmark = pytest.mark.django_db


def _offer(client, to_user, trips=(), vehicles=()):
    body = {"to_user": to_user, "trips": list(trips), "vehicles": list(vehicles)}
    return call(client, "POST", f"{API}/transfers", body)


def _make_offer(from_user, to_user, kind="trip", object_id=0, *, days=30, summary=None):
    """An offer row written as the owner role (for recipients the API would refuse)."""
    with as_owner():
        return TransferOffer.objects.create(
            from_user=from_user,
            to_user=to_user,
            kind=kind,
            object_id=object_id,
            batch="00000000-0000-0000-0000-000000000001",
            summary=summary or {"title": "Synthetic"},
            expires_at=timezone.now() + dt.timedelta(days=days),
        )


def _sql(sql, params):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchone()[0]


def _owner_of(trip_id):
    with as_owner():
        return Trip.objects.get(pk=trip_id).owner_id


# --- Offering ----------------------------------------------------------------------------------

# trip -> expected POST /transfers status per actor (alice offers to carol; carol to admin)
OFFER_ALICES_TRIP = {
    "family": (403, 200, 403, 403, 403, 401, 401),
    "participants": (404, 200, 403, 404, 404, 401, 401),
    "private": (404, 200, 404, 404, 404, 401, 401),
}


@pytest.mark.parametrize("vis", list(OFFER_ALICES_TRIP))
@pytest.mark.parametrize("actor", ACTORS)
def test_offer_alices_trip_per_actor(client, scenario, vis, actor):
    f = scenario
    expected = OFFER_ALICES_TRIP[vis][ACTORS.index(actor)]
    as_actor(client, f, actor)
    to = f.admin if actor == "carol" else f.carol
    response = _offer(client, to.pk, trips=[f.trips[vis].pk])
    assert response.status_code == expected, response.content[:300]
    with as_owner():
        assert TransferOffer.objects.filter(object_id=f.trips[vis].pk).exists() is (expected == 200)


@pytest.mark.parametrize("actor", ACTORS)
def test_every_active_account_offers_its_own_trip(client, scenario, actor):
    """A Viewer too: their trips are frozen until transferred (D-300), and this is how."""
    f = scenario
    owner = getattr(f, actor)
    if owner is None:
        assert _offer(client, f.alice.pk, trips=[f.trips["family"].pk]).status_code == 401
        return
    with as_owner():
        own = TripFactory(owner=owner, visibility="private")
    as_actor(client, f, actor)
    to = f.bob if actor == "alice" else f.alice
    response = _offer(client, to.pk, trips=[own.pk])
    assert response.status_code == (401 if actor == "ivan" else 200), response.content[:300]
    if actor != "ivan":
        body = response.json()
        assert [(o["kind"], o["object_id"], o["status"]) for o in body["offers"]] == [
            ("trip", own.pk, "pending")
        ]
        assert body["offers"][0]["summary"]["title"] == own.title


@pytest.mark.parametrize(
    ("recipient", "status"),
    [("victor", 422), ("ivan", 422), ("alice", 422), ("admin", 200), ("bob", 200)],
)
def test_who_can_receive(client, scenario, recipient, status):
    f = scenario
    as_actor(client, f, "alice")
    response = _offer(client, getattr(f, recipient).pk, trips=[f.trips["family"].pk])
    assert response.status_code == status, response.content[:300]


def test_recipients_list_admins_and_members_only(client, scenario):
    f = scenario
    as_actor(client, f, "alice")
    body = call(client, "GET", f"{API}/transfers/recipients").json()
    assert {r["id"] for r in body} == {f.admin.pk, f.bob.pk, f.carol.pk}
    assert all(r["has_person"] for r in body)


def test_a_candidate_trip_isnt_offered(client, scenario):
    f = scenario
    with as_owner():
        candidate = TripFactory(owner=f.alice, status="candidate")
    as_actor(client, f, "alice")
    assert _offer(client, f.bob.pk, trips=[candidate.pk]).status_code == 422


def test_a_bulk_offer_is_one_batch_all_or_nothing(client, scenario):
    f = scenario
    as_actor(client, f, "alice")
    ids = [f.trips["family"].pk, f.trips["private"].pk]
    refused = _offer(client, f.bob.pk, trips=[*ids, f.admin_private_trip.pk])
    assert refused.status_code == 404
    with as_owner():
        assert not TransferOffer.objects.exists()
    body = _offer(client, f.bob.pk, trips=ids).json()
    assert len({o["batch"] for o in body["offers"]}) == 1
    assert sorted(o["object_id"] for o in body["offers"]) == sorted(ids)


def test_a_trip_is_offered_once_at_a_time(client, scenario):
    f = scenario
    as_actor(client, f, "alice")
    assert _offer(client, f.bob.pk, trips=[f.trips["family"].pk]).status_code == 200
    again = _offer(client, f.carol.pk, trips=[f.trips["family"].pk])
    assert again.status_code == 409


def test_the_recipient_is_emailed_without_names(client, scenario, settings):
    settings.NOTIFY_CHANNELS = ["email"]
    f = scenario
    as_actor(client, f, "alice")
    body = _offer(client, f.bob.pk, trips=[f.trips["family"].pk, f.trips["private"].pk]).json()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT args FROM procrastinate_jobs WHERE task_name = 'trips.notify_transfer_offer'"
        )
        args = [json.loads(a) if isinstance(a, str) else a for (a,) in cursor.fetchall()]
    assert args == [{"batch": body["batch"], "to_user": f.bob.pk}]
    assert transfers.notify_recipient(body["batch"], f.bob.pk) is True
    (message,) = mail.outbox
    assert message.to == [f.bob.email]
    assert "2 trips" in message.subject
    text = message.subject + message.body
    assert "/app/transfers" in text
    for secret in (f.trips["family"].title, f.trips["private"].title, "Alice"):
        assert secret not in text


# --- Accepting ---------------------------------------------------------------------------------


@pytest.mark.parametrize("actor", ACTORS)
def test_accept_an_offer_made_to_the_actor(client, scenario, actor):
    """alice offers her family trip to the actor; only an Admin or Member recipient accepts."""
    f = scenario
    trip = f.trips["family"]
    recipient = f.carol if actor in ("alice", "anon") else getattr(f, actor)
    offer = _make_offer(f.alice, recipient, object_id=trip.pk)
    as_actor(client, f, actor)
    response = call(client, "POST", f"{API}/transfers/accept", {"ids": [offer.pk]})
    expected = {"admin": 200, "alice": 403, "bob": 200, "carol": 200, "victor": 403}.get(actor, 401)
    assert response.status_code == expected, response.content[:300]
    assert _owner_of(trip.pk) == (recipient.pk if expected == 200 else f.alice.pk)


@pytest.mark.parametrize("actor", ACTORS)
def test_only_the_recipient_accepts(client, scenario, actor):
    f = scenario
    offer = _make_offer(f.alice, f.carol, object_id=f.trips["family"].pk)
    as_actor(client, f, actor)
    response = call(client, "POST", f"{API}/transfers/accept", {"ids": [offer.pk]})
    expected = {"admin": 404, "alice": 403, "bob": 404, "carol": 200, "victor": 404}.get(actor, 401)
    assert response.status_code == expected, response.content[:300]


def test_accept_changes_the_owner_and_nothing_else(client, scenario):
    f = scenario
    trip = f.trips["participants"]
    with as_owner():
        trip.purpose = f.alice_purpose
        trip.save(update_fields=["purpose"])
        leg = LegFactory(trip=trip, author=f.alice, sequence=1)
        route = RouteFactory(leg=leg, created_by=f.alice)
        leg.current_route = route
        leg.save(update_fields=["current_route"])
        note = TripNote.objects.create(trip=trip, author=f.bob, body="Bob's synthetic note")
        people = set(
            TripParticipant.objects.filter(trip=trip).values_list("person", "public_consent")
        )
        routes = list(Route.objects.filter(leg__trip=trip).values_list("pk", "version", "kind"))
    as_actor(client, f, "alice")
    offer = _offer(client, f.carol.pk, trips=[trip.pk]).json()["offers"][0]
    as_actor(client, f, "carol")
    response = call(client, "POST", f"{API}/transfers/accept", {"ids": [offer["id"]]})
    assert response.status_code == 200, response.content[:300]
    assert response.json()["trips"] == [trip.pk]
    with as_owner():
        trip.refresh_from_db()
        assert trip.owner_id == f.carol.pk
        # The purpose is carol's own "Vacation" now (made for her: she had none).
        assert trip.purpose.owner_id == f.carol.pk and trip.purpose.name == "Vacation"
        assert Purpose.objects.filter(owner=f.alice, name="Vacation").exists()
        leg.refresh_from_db()
        assert (leg.author_id, leg.is_contribution, leg.current_route_id) == (
            f.alice.pk,
            False,
            route.pk,
        )
        assert (
            list(Route.objects.filter(leg__trip=trip).values_list("pk", "version", "kind"))
            == routes
        )
        assert TripNote.objects.get(pk=note.pk).author_id == f.bob.pk
        assert (
            set(TripParticipant.objects.filter(trip=trip).values_list("person", "public_consent"))
            == people
        )
        audit = AuditLog.objects.get(action="transfer_accept")
        assert audit.actor_id == f.carol.pk
        assert audit.details["trips"] == [trip.pk]
        assert audit.details["from_users"] == [f.alice.pk]
        assert TransferOffer.objects.get(pk=offer["id"]).status == "accepted"
    # Carol edits it now; alice (not on it) no longer sees it; bob (on it) still does.
    set_context(f.carol.pk)
    trip.refresh_from_db()
    assert policy.trip_access(f.carol, trip)["edit"]
    assert not Trip.objects.filter(pk=trip.pk, owner=f.alice).exists()
    set_context(f.alice.pk)
    assert not Trip.objects.filter(pk=trip.pk).exists()
    set_context(f.bob.pk)
    assert Trip.objects.filter(pk=trip.pk).exists()


def test_the_old_owner_stays_on_the_trip_when_their_person_is(client, scenario):
    f = scenario
    trip = f.trips["participants"]
    with as_owner():
        ParticipantFactory(trip=trip, person=f.alice.person, added_by=f.alice)
    offer = _make_offer(f.alice, f.carol, object_id=trip.pk)
    as_actor(client, f, "carol")
    assert call(client, "POST", f"{API}/transfers/accept", {"ids": [offer.pk]}).status_code == 200
    set_context(f.alice.pk)
    seen = Trip.objects.get(pk=trip.pk)
    assert seen.owner_id == f.carol.pk
    access = policy.trip_access(f.alice, seen)
    assert access["contribute"] and not access["edit"] and not access["transfer"]


def test_an_existing_purpose_of_the_same_name_is_reused(client, scenario):
    f = scenario
    trip = f.trips["family"]
    with as_owner():
        trip.purpose = f.alice_purpose
        trip.save(update_fields=["purpose"])
        carols = Purpose.objects.create(owner=f.carol, name="vacation")
    offer = _make_offer(f.alice, f.carol, object_id=trip.pk)
    as_actor(client, f, "carol")
    assert call(client, "POST", f"{API}/transfers/accept", {"ids": [offer.pk]}).status_code == 200
    with as_owner():
        assert Trip.objects.get(pk=trip.pk).purpose_id == carols.pk


def test_detection_evidence_is_dropped_and_remembered(client, scenario):
    f = scenario
    trip = f.trips["private"]
    with as_owner():
        TripDetection.objects.create(
            trip=trip,
            owner=f.alice,
            kind="overnight",
            fingerprint="f" * 64,
            time_range=(timezone.now() - dt.timedelta(days=3), timezone.now()),
            content_hash="c" * 64,
            source_hash="s" * 64,
        )
    offer = _make_offer(f.alice, f.carol, object_id=trip.pk)
    as_actor(client, f, "carol")
    assert call(client, "POST", f"{API}/transfers/accept", {"ids": [offer.pk]}).status_code == 200
    with as_owner():
        assert not TripDetection.objects.filter(trip=trip).exists()
        assert RejectedCandidate.objects.filter(owner=f.alice, fingerprint="f" * 64).exists()


def test_a_viewer_owners_frozen_trip_moves_to_a_member(client, scenario):
    f = scenario
    with as_owner():
        frozen = TripFactory(owner=f.victor, visibility="private")
    as_actor(client, f, "victor")
    body = _offer(client, f.alice.pk, trips=[frozen.pk]).json()
    as_actor(client, f, "alice")
    ids = [o["id"] for o in body["offers"]]
    assert call(client, "POST", f"{API}/transfers/accept", {"ids": ids}).status_code == 200
    assert _owner_of(frozen.pk) == f.alice.pk
    set_context(f.alice.pk)
    assert policy.trip_access(f.alice, Trip.objects.get(pk=frozen.pk))["edit"]


def test_accept_all_or_nothing(client, scenario):
    f = scenario
    good = _make_offer(f.alice, f.carol, object_id=f.trips["family"].pk)
    stale = _make_offer(f.alice, f.carol, object_id=f.trips["private"].pk)
    with as_owner():
        Trip.objects.filter(pk=f.trips["private"].pk).update(owner=f.bob)  # no longer hers
    as_actor(client, f, "carol")
    response = call(client, "POST", f"{API}/transfers/accept", {"ids": [good.pk, stale.pk]})
    assert response.status_code == 409
    assert _owner_of(f.trips["family"].pk) == f.alice.pk
    with as_owner():
        assert TransferOffer.objects.get(pk=good.pk).status == "pending"


# --- Declining, withdrawing, expiry --------------------------------------------------------------


@pytest.mark.parametrize("actor", ACTORS)
def test_decline_and_withdraw_per_actor(client, scenario, actor):
    f = scenario
    offer = _make_offer(f.alice, f.carol, object_id=f.trips["family"].pk)
    as_actor(client, f, actor)
    decline = call(client, "POST", f"{API}/transfers/decline", {"ids": [offer.pk]})
    withdraw = call(client, "POST", f"{API}/transfers/withdraw", {"ids": [offer.pk]})
    expected = {
        "admin": (404, 404),
        "alice": (403, 200),
        "bob": (404, 404),
        "carol": (200, 403),
        "victor": (404, 404),
    }.get(actor, (401, 401))
    assert (decline.status_code, withdraw.status_code) == expected
    with as_owner():
        status = TransferOffer.objects.get(pk=offer.pk).status
    assert status == {"alice": "withdrawn", "carol": "declined"}.get(actor, "pending")


def test_an_answered_offer_cant_be_accepted(client, scenario):
    f = scenario
    offer = _make_offer(f.alice, f.carol, object_id=f.trips["family"].pk)
    as_actor(client, f, "carol")
    assert call(client, "POST", f"{API}/transfers/decline", {"ids": [offer.pk]}).status_code == 200
    assert call(client, "POST", f"{API}/transfers/accept", {"ids": [offer.pk]}).status_code == 409
    assert _owner_of(f.trips["family"].pk) == f.alice.pk


def test_an_expired_offer(client, scenario):
    f = scenario
    trip = f.trips["family"]
    offer = _make_offer(f.alice, f.carol, object_id=trip.pk, days=-1)
    as_actor(client, f, "carol")
    listed = call(client, "GET", f"{API}/transfers").json()
    assert [(o["id"], o["status"], o["can_accept"]) for o in listed["incoming"]] == [
        (offer.pk, "expired", False)
    ]
    assert call(client, "POST", f"{API}/transfers/accept", {"ids": [offer.pk]}).status_code == 409
    # Even straight to the function.
    set_context(f.carol.pk)
    assert (
        _rolled_back(lambda: _sql("SELECT app.accept_transfer_offers(%s)", [[offer.pk]])) is False
    )
    # The offerer may offer it again (the old one is marked expired).
    as_actor(client, f, "alice")
    assert _offer(client, f.bob.pk, trips=[trip.pk]).status_code == 200
    with as_owner():
        assert TransferOffer.objects.get(pk=offer.pk).status == "expired"


def test_deleting_the_trip_withdraws_its_offer(client, scenario):
    f = scenario
    offer = _make_offer(f.alice, f.carol, object_id=f.trips["private"].pk)
    as_actor(client, f, "alice")
    response = call(client, "DELETE", f"{API}/trips/{f.trips['private'].pk}")
    assert response.status_code in (200, 204), response.content[:300]
    with as_owner():
        assert TransferOffer.objects.get(pk=offer.pk).status == "withdrawn"


def test_lists_show_each_side_its_own(client, scenario):
    f = scenario
    _make_offer(f.alice, f.carol, object_id=f.trips["family"].pk)
    as_actor(client, f, "alice")
    alice = call(client, "GET", f"{API}/transfers").json()
    assert (len(alice["incoming"]), len(alice["outgoing"])) == (0, 1)
    assert alice["outgoing"][0]["can_withdraw"] and not alice["outgoing"][0]["can_accept"]
    as_actor(client, f, "carol")
    carol = call(client, "GET", f"{API}/transfers").json()
    assert (len(carol["incoming"]), len(carol["outgoing"])) == (1, 0)
    assert carol["incoming"][0]["can_accept"] and carol["can_receive"]
    for actor in ("admin", "bob", "victor"):
        as_actor(client, f, actor)
        other = call(client, "GET", f"{API}/transfers").json()
        assert other["incoming"] == other["outgoing"] == []
    as_actor(client, f, "victor")
    assert call(client, "GET", f"{API}/transfers").json()["can_receive"] is False


# --- Merge and join: a pending offer blocks them, and they block offers ------------------------


def test_a_pending_offer_blocks_a_merge_and_an_expired_one_doesnt(client, scenario):
    f = scenario
    family, public = f.trips["family"], f.trips["public"]
    offer = _make_offer(f.alice, f.carol, object_id=public.pk)
    set_context(f.alice.pk)
    assert (
        _rolled_back(lambda: _sql("SELECT app.merge_trips(%s, %s)", [family.pk, public.pk]))
        is False
    )
    with as_owner():
        TransferOffer.objects.filter(pk=offer.pk).update(
            expires_at=timezone.now() - dt.timedelta(minutes=1)
        )
    set_context(f.alice.pk)
    assert _rolled_back(
        lambda: _sql("SELECT app.merge_trips(%s, %s)", [family.pk, public.pk])
    ) not in (False, None)


def test_a_merged_away_trip_cant_be_offered_or_accepted(client, scenario):
    f = scenario
    family, public = f.trips["family"], f.trips["public"]
    offer = _make_offer(f.alice, f.carol, object_id=public.pk, days=-1)  # expired: no block
    set_context(f.alice.pk)
    _sql("SELECT app.merge_trips(%s, %s)", [family.pk, public.pk])
    as_actor(client, f, "alice")
    assert _offer(client, f.carol.pk, trips=[public.pk]).status_code == 404
    with as_owner():
        TransferOffer.objects.filter(pk=offer.pk).update(
            expires_at=timezone.now() + dt.timedelta(days=1)
        )
    as_actor(client, f, "carol")
    assert call(client, "POST", f"{API}/transfers/accept", {"ids": [offer.pk]}).status_code == 409


# --- SQL level, as travel_app ------------------------------------------------------------------


@pytest.mark.parametrize("actor", ACTORS)
def test_offers_are_never_inserted_or_deleted_directly(scenario, actor):
    f = scenario
    user = getattr(f, actor)
    set_context(user.pk if user else None)
    inserted = _rolled_back(
        lambda: (
            TransferOffer.objects.create(
                from_user_id=user.pk if user else f.alice.pk,
                to_user_id=f.carol.pk,
                kind="trip",
                object_id=f.trips["family"].pk,
                batch="00000000-0000-0000-0000-000000000002",
                expires_at=timezone.now() + dt.timedelta(days=1),
            )
            and True
        )
    )
    assert inserted is False
    offer = _make_offer(f.alice, f.carol, object_id=f.trips["family"].pk)
    set_context(user.pk if user else None)
    assert _rolled_back(lambda: TransferOffer.objects.filter(pk=offer.pk).delete()[0]) in (0, False)


@pytest.mark.parametrize("actor", ACTORS)
def test_offers_are_read_by_their_two_accounts_only(scenario, actor):
    f = scenario
    offer = _make_offer(f.alice, f.carol, object_id=f.trips["family"].pk)
    user = getattr(f, actor)
    set_context(user.pk if user else None)
    assert TransferOffer.objects.filter(pk=offer.pk).exists() is (actor in ("alice", "carol"))


def test_a_plain_update_only_declines_or_withdraws(scenario):
    f = scenario
    offer = _make_offer(f.alice, f.carol, object_id=f.trips["family"].pk)

    def update(**values):
        return _rolled_back(lambda: TransferOffer.objects.filter(pk=offer.pk).update(**values))

    set_context(f.carol.pk)
    assert update(status="accepted") is False
    assert update(status="withdrawn") is False
    assert update(to_user_id=f.bob.pk) is False
    assert update(summary={"title": "Other"}) is False
    assert update(status="declined") == 1
    set_context(f.alice.pk)
    assert update(status="declined") is False
    assert update(status="expired") is False  # not past its date
    assert update(status="withdrawn") == 1


@pytest.mark.parametrize("actor", ACTORS)
def test_offer_function_checks_the_caller(scenario, actor):
    """Calling `app.offer_transfers` for alice's trip directly: only alice."""
    f = scenario
    user = getattr(f, actor)
    set_context(user.pk if user else None)
    to = f.admin if actor == "carol" else f.carol
    made = _rolled_back(
        lambda: _sql(
            "SELECT app.offer_transfers(%s, %s, %s, now() + interval '1 day')",
            [to.pk, [f.trips["family"].pk], []],
        )
    )
    assert (made is not False) is (actor == "alice")


@pytest.mark.parametrize("actor", ACTORS)
def test_accept_function_checks_the_caller(scenario, actor):
    """Calling `app.accept_transfer_offers` directly on an offer to carol: only carol."""
    f = scenario
    offer = _make_offer(f.alice, f.carol, object_id=f.trips["family"].pk)
    user = getattr(f, actor)
    set_context(user.pk if user else None)
    result = _rolled_back(lambda: _sql("SELECT app.accept_transfer_offers(%s)", [[offer.pk]]))
    assert (result is not False) is (actor == "carol")


def test_a_viewer_cant_accept_even_an_offer_made_to_them(scenario):
    f = scenario
    offer = _make_offer(f.alice, f.victor, object_id=f.trips["family"].pk)
    set_context(f.victor.pk)
    assert (
        _rolled_back(lambda: _sql("SELECT app.accept_transfer_offers(%s)", [[offer.pk]])) is False
    )


def test_the_owner_change_stays_closed_outside_a_transfer(scenario):
    f = scenario
    set_context(f.alice.pk)
    assert (
        _rolled_back(
            lambda: Trip.objects.filter(pk=f.trips["family"].pk).update(owner_id=f.carol.pk)
        )
        is False
    )


def test_transfer_pending_is_no_oracle(scenario):
    f = scenario
    _make_offer(f.alice, f.bob, object_id=f.trips["private"].pk)
    set_context(f.carol.pk)
    assert _sql("SELECT app.transfer_pending('trip', %s)", [f.trips["private"].pk]) is False
    set_context(f.alice.pk)
    assert _sql("SELECT app.transfer_pending('trip', %s)", [f.trips["private"].pk]) is True


# --- Vehicles ----------------------------------------------------------------------------------


def test_a_vehicle_owned_by_the_offerers_person_changes_owner_today(client, scenario):
    f = scenario
    as_actor(client, f, "alice")
    body = _offer(client, f.bob.pk, vehicles=[f.vehicle.pk]).json()
    assert body["offers"][0]["summary"]["name"] == "Alice's car"
    as_actor(client, f, "bob")
    ids = [o["id"] for o in body["offers"]]
    response = call(client, "POST", f"{API}/transfers/accept", {"ids": ids})
    assert response.status_code == 200, response.content[:300]
    with as_owner():
        vehicle = Vehicle.objects.get(pk=f.vehicle.pk)
        assert vehicle.created_by_id == f.bob.pk
        periods = sorted(
            VehicleOwnership.objects.filter(vehicle=vehicle).values_list(
                "owner_person_id", "valid_from", "valid_to"
            ),
            key=lambda p: p[1] or dt.date.min,
        )
        today = dt.date.today()
        assert periods == [(f.alice.person.pk, None, today), (f.bob.person.pk, today, None)]
        assert policy.vehicle_manager_id(vehicle) == f.bob.pk


def test_a_vehicle_owned_by_someone_without_an_account_changes_creator(client, scenario):
    f = scenario
    as_actor(client, f, "admin")
    body = _offer(client, f.carol.pk, vehicles=[f.kid_vehicle.pk]).json()
    as_actor(client, f, "carol")
    ids = [o["id"] for o in body["offers"]]
    assert call(client, "POST", f"{API}/transfers/accept", {"ids": ids}).status_code == 200
    with as_owner():
        vehicle = Vehicle.objects.get(pk=f.kid_vehicle.pk)
        assert vehicle.created_by_id == f.carol.pk
        assert list(
            VehicleOwnership.objects.filter(vehicle=vehicle).values_list(
                "owner_person_id", flat=True
            )
        ) == [f.kid.pk]
        assert policy.vehicle_manager_id(vehicle) == f.carol.pk


@pytest.mark.parametrize(
    ("actor", "vehicle", "status"),
    [
        ("carol", "carol_entered_vehicle", 403),  # alice manages it (today's owner)
        ("alice", "carol_entered_vehicle", 200),
        ("admin", "vehicle", 403),  # the Admin edits it but doesn't manage it
        ("bob", "hidden_vehicle", 404),
        ("victor", "vehicle", 403),
    ],
)
def test_only_the_managing_user_offers_a_vehicle(client, scenario, actor, vehicle, status):
    f = scenario
    as_actor(client, f, actor)
    to = f.bob if actor != "bob" else f.carol
    assert _offer(client, to.pk, vehicles=[getattr(f, vehicle).pk]).status_code == status


def test_a_vehicle_needs_the_recipients_person(client, scenario):
    f = scenario
    with as_owner():
        f.carol.person = None
        f.carol.save(update_fields=["person"])
    as_actor(client, f, "alice")
    assert _offer(client, f.carol.pk, vehicles=[f.vehicle.pk]).status_code == 422


def test_a_vehicle_offered_isnt_merged(client, scenario):
    f = scenario
    _make_offer(f.alice, f.bob, kind="vehicle", object_id=f.vehicle.pk, summary={"name": "x"})
    as_actor(client, f, "alice")
    response = call(
        client,
        "POST",
        f"{API}/vehicles/merge",
        {"source_id": f.hidden_vehicle.pk, "target_id": f.vehicle.pk},
    )
    assert response.status_code == 409, response.content[:300]


def test_the_instant_handover_needs_an_offer_now(client, scenario):
    """D-240's "recording a family member with an account as today's owner hands it over at
    once" is now an offer they accept (D-360); a person without an account is as before."""
    f = scenario
    as_actor(client, f, "alice")
    path = f"{API}/vehicles/{f.vehicle.pk}/ownership"
    to_bob = call(client, "PUT", path, {"periods": [{"owner_person_id": f.bob.person.pk}]})
    assert to_bob.status_code == 422, to_bob.content[:300]
    assert "offer" in to_bob.json()["detail"]
    past = {"owner_person_id": f.bob.person.pk, "valid_to": "2020-01-01"}
    now = {"owner_person_id": f.alice.person.pk, "valid_from": "2020-01-01"}
    assert call(client, "PUT", path, {"periods": [past, now]}).status_code == 200
    with as_owner():
        kid = f.kid
    as_actor(client, f, "admin")
    kid_path = f"{API}/vehicles/{f.kid_vehicle.pk}/ownership"
    assert (
        call(client, "PUT", kid_path, {"periods": [{"owner_person_id": kid.pk}]}).status_code == 200
    )


def test_a_future_period_cant_hand_a_vehicle_over_either(client, scenario):
    """Delta review M-1: "Bob from next month" would make Bob the managing user on that day
    without his consent; a future owner with an account needs an offer too (D-400). Future
    periods of people without an account, or of the caller, are as before."""
    f = scenario
    soon = (timezone.localdate() + dt.timedelta(days=30)).isoformat()
    as_actor(client, f, "alice")
    path = f"{API}/vehicles/{f.vehicle.pk}/ownership"
    mine = {"owner_person_id": f.alice.person.pk, "valid_to": soon}
    to_bob = {"owner_person_id": f.bob.person.pk, "valid_from": soon}
    refused = call(client, "PUT", path, {"periods": [mine, to_bob]})
    assert refused.status_code == 422, refused.content[:300]
    assert "offer" in refused.json()["detail"]
    created = call(
        client, "POST", f"{API}/vehicles", {"nickname": "Later Bob's", "ownership": [mine, to_bob]}
    )
    assert created.status_code == 422, created.content[:300]
    dealer = {"outside_owner_name": "Synthetic dealer", "valid_from": soon}
    assert call(client, "PUT", path, {"periods": [mine, dealer]}).status_code == 200
    as_actor(client, f, "admin")
    kid_path = f"{API}/vehicles/{f.kid_vehicle.pk}/ownership"
    later_kid = [
        {"owner_person_id": f.admin.person.pk, "valid_to": soon},
        {"owner_person_id": f.kid.pk, "valid_from": soon},
    ]
    assert call(client, "PUT", kid_path, {"periods": later_kid}).status_code == 200


def test_a_direct_future_period_write_cant_hand_a_vehicle_over(scenario):
    f = scenario
    soon = timezone.localdate() + dt.timedelta(days=30)
    set_context(f.alice.pk)

    def write():
        with transaction.atomic():
            VehicleOwnership.objects.filter(vehicle=f.vehicle).update(valid_to=soon)
            VehicleOwnership.objects.create(
                vehicle=f.vehicle, owner_person=f.bob.person, valid_from=soon, created_by=f.alice
            )
            return True

    assert _rolled_back(write) is False
    set_context(f.alice.pk)
    periods = [
        {"owner_person_id": f.alice.person.pk, "valid_to": soon.isoformat()},
        {"owner_person_id": f.bob.person.pk, "valid_from": soon.isoformat()},
    ]

    def replace():
        _sql(
            "SELECT app.replace_vehicle_ownership(%s, %s::jsonb)",
            [f.vehicle.pk, json.dumps(periods)],
        )
        return True

    assert _rolled_back(replace) is False


def test_a_direct_period_write_cant_hand_a_vehicle_over(scenario):
    f = scenario
    set_context(f.alice.pk)

    def write():
        with transaction.atomic():
            VehicleOwnership.objects.filter(vehicle=f.vehicle).update(owner_person=f.bob.person)
            return True

    assert _rolled_back(write) is False
    set_context(f.alice.pk)
    assert (
        _rolled_back(lambda: Vehicle.objects.filter(pk=f.vehicle.pk).update(created_by=f.bob))
        is False
    )


def test_sql_errors_are_mapped(scenario):
    """`_call` turns the functions' refusals into statuses without leaking anything else."""
    f = scenario
    set_context(f.carol.pk)
    with pytest.raises(transfers.TripError) as refused:
        transfers._call(
            "SELECT app.offer_transfers(%s, %s, %s, now() + interval '1 day')",
            [f.admin.pk, [f.trips["family"].pk], []],
        )
    assert refused.value.status == 403
    with pytest.raises(DatabaseError):
        transfers._call("SELECT 1/0", [])


def test_the_recipients_browser_is_pushed_the_same_offer_without_names(
    client, scenario, settings, monkeypatch
):
    """Item 43i: the push channel carries the offer too (title generic, path /app/transfers)."""
    from tests.test_webpush import ENDPOINT, Browser, FakePushService
    from travel.accounts import webpush
    from travel.accounts.models import PushSubscription

    settings.VAPID_PRIVATE_KEY = webpush.generate_private_key()
    settings.VAPID_SUBJECT = "https://travel.example.org"
    settings.NOTIFY_CHANNELS = ["email", "webpush"]
    fake = FakePushService()
    monkeypatch.setattr(webpush, "_session", lambda: fake)
    f = scenario
    browser = Browser()
    with as_owner():
        PushSubscription.objects.create(
            user=f.bob, endpoint=ENDPOINT, p256dh=browser.p256dh, auth=browser.auth_b64
        )
    as_actor(client, f, "alice")
    body = _offer(client, f.bob.pk, trips=[f.trips["family"].pk, f.trips["private"].pk]).json()
    assert transfers.notify_recipient(body["batch"], f.bob.pk) is True
    (sent,) = fake.posts
    pushed = browser.decrypt(sent["data"])
    assert pushed["path"] == "/app/transfers"
    assert pushed["title"] == webpush.APP_TITLE
    assert "2 trips" in pushed["body"]
    text = json.dumps(pushed)
    for secret in (f.trips["family"].title, f.trips["private"].title, "Alice", f.bob.email):
        assert secret not in text
    assert len(mail.outbox) == 1  # email still goes out beside it


def test_without_a_subscription_the_offer_is_only_emailed(client, scenario, settings, monkeypatch):
    from tests.test_webpush import FakePushService
    from travel.accounts import webpush

    settings.VAPID_PRIVATE_KEY = webpush.generate_private_key()
    settings.NOTIFY_CHANNELS = ["email", "webpush"]
    fake = FakePushService()
    monkeypatch.setattr(webpush, "_session", lambda: fake)
    f = scenario
    as_actor(client, f, "alice")
    body = _offer(client, f.bob.pk, trips=[f.trips["family"].pk]).json()
    assert transfers.notify_recipient(body["batch"], f.bob.pk) is True
    assert fake.posts == []
    assert len(mail.outbox) == 1
