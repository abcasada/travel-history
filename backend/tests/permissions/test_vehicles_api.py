"""Vehicles (work-order item 23, T21, D-240) for every actor of the synthetic family
(tests/permissions/conftest.py): permissions.md §6.3 rows "Vehicle: …", checked

1. at the SQL level as `travel_app` with the actor's RLS context (the functions and triggers of
   vehicles migration 0003), and through travel.core.policy (the harness of test_matrix.py);
2. through the API, every endpoint (404 for what the caller can't see, 403 for a visible thing
   they may not change, 401 signed out or deactivated);
3. the "is it this one?" plate check never discloses: it answers only true/false, false for
   hidden and missing vehicles, never lets the caller read a plate, and is rate-limited;
4. exactly one owner at any time (overlaps and gaps refused by the database);
5. merge integrity (legs on anyone's trip, earlier merges, ownership, plate, audit log) and the
   distance statistics folding merged vehicles and keeping hidden ones unnamed.
"""

import datetime as dt
import json

import pytest
from django.contrib.auth.models import AnonymousUser
from django.db import connection

from tests.factories import RouteFactory
from tests.helpers import as_owner
from tests.permissions.test_matrix import _rolled_back, sees, updates
from tests.permissions.test_trips_api import ACTORS, API, as_actor, call
from travel.accounts.models import AuditLog
from travel.core import policy
from travel.core.rls import set_context
from travel.trips.models import Leg
from travel.vehicles.models import Vehicle, VehicleOwnership, VehiclePrivate

# The plate check counts guesses in the rate limiter's own database.
pytestmark = pytest.mark.django_db(databases=["default", "ratelimit"])

T, F = True, False
R = (401, 401)  # ivan (deactivated) and anonymous


def _sql(statement: str, params) -> object:
    with connection.cursor() as cursor:
        cursor.execute(statement, params)
        row = cursor.fetchone()
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")  # the deferred ownership triggers
        return row[0] if row else None


def _plate(f, vehicle, guess="1234"):
    return _sql("SELECT app.vehicle_plate_matches(%s, %s)", [vehicle.pk, guess]) is True


def _replace(f, vehicle, periods):
    def run():
        _sql(
            "SELECT app.replace_vehicle_ownership(%s, %s::jsonb)", [vehicle.pk, json.dumps(periods)]
        )
        return True

    return _rolled_back(run)


def _merge(f, source, target):
    def run():
        _sql("SELECT app.merge_vehicle(%s, %s, false)", [source.pk, target.pk])
        return True

    return _rolled_back(run)


def _deletes(vehicle):
    def run():
        deleted = Vehicle.objects.filter(pk=vehicle.pk).delete()[0] > 0
        _sql("SELECT 1", [])
        return deleted

    return _rolled_back(run)


def _with_hidden_plate(f, probe):
    def run():
        with as_owner():
            VehiclePrivate.objects.create(
                vehicle=f.hidden_vehicle, plate="SYN9876", plate_last4="9876"
            )
        return probe()

    return _rolled_back(run)


def _owned_by(person_id):
    return [{"owner_person_id": person_id, "valid_from": None, "valid_to": None}]


def _own_period(f):
    return VehicleOwnership.objects.filter(vehicle=f.vehicle).values_list("pk", flat=True).first()


# name -> (sql probe(f, actor), policy probe(f, user))
ACTIONS = {
    "check_plate": (
        lambda f, a: _plate(f, f.vehicle),
        lambda f, u: policy.can_check_vehicle_plate(u, f.vehicle),
    ),
    "check_plate:hidden_vehicle": (
        lambda f, a: _with_hidden_plate(f, lambda: _plate(f, f.hidden_vehicle, "9876")),
        lambda f, u: policy.can_check_vehicle_plate(u, f.hidden_vehicle),
    ),
    "replace_ownership": (
        lambda f, a: _replace(f, f.vehicle, _owned_by(f.alice.person_id)),
        lambda f, u: policy.can_manage_vehicle(u, f.vehicle),
    ),
    "replace_ownership:kid_vehicle": (
        lambda f, a: _replace(f, f.kid_vehicle, _owned_by(f.kid.pk)),
        lambda f, u: policy.can_manage_vehicle(u, f.kid_vehicle),
    ),
    "replace_ownership:hidden_vehicle": (
        lambda f, a: _replace(f, f.hidden_vehicle, _owned_by(f.alice.person_id)),
        lambda f, u: policy.can_manage_vehicle(u, f.hidden_vehicle),
    ),
    # Alice's private person: only she can see them, so only she can record them as an owner.
    "replace_ownership:private_person": (
        lambda f, a: _replace(f, f.vehicle, _owned_by(f.alices_private_person.pk)),
        lambda f, u: (
            policy.can_manage_vehicle(u, f.vehicle)
            and policy.can_view_person(u, f.alices_private_person)
        ),
    ),
    "set_owner_row_to_private_person": (
        lambda f, a: updates(
            VehicleOwnership, _own_period(f), owner_person=f.alices_private_person
        ),
        lambda f, u: (
            policy.can_manage_vehicle(u, f.vehicle)
            and policy.can_view_person(u, f.alices_private_person)
        ),
    ),
    "merge:carol_entered_into_vehicle": (
        lambda f, a: _merge(f, f.carol_entered_vehicle, f.vehicle),
        lambda f, u: policy.can_merge_vehicles(u, f.carol_entered_vehicle, f.vehicle),
    ),
    "merge:kid_into_vehicle": (
        lambda f, a: _merge(f, f.kid_vehicle, f.vehicle),
        lambda f, u: policy.can_merge_vehicles(u, f.kid_vehicle, f.vehicle),
    ),
    "merge:hidden_into_vehicle": (
        lambda f, a: _merge(f, f.hidden_vehicle, f.vehicle),
        lambda f, u: policy.can_merge_vehicles(u, f.hidden_vehicle, f.vehicle),
    ),
    "delete_unused_vehicle": (
        lambda f, a: _deletes(f.carol_entered_vehicle),
        lambda f, u: policy.can_delete_vehicle(u, f.carol_entered_vehicle),
    ),
    "delete_vehicle_a_leg_uses": (
        lambda f, a: _rolled_back(lambda: _with_leg_vehicle(f) and _deletes(f.vehicle) is True),
        None,  # the policy allows the managing user; the database refuses it (in use)
    ),
    "read_plate:hidden_vehicle": (
        lambda f, a: _with_hidden_plate(f, lambda: sees(VehiclePrivate, f.hidden_vehicle.pk)),
        lambda f, u: policy.can_view_vehicle_private(u, f.hidden_vehicle),
    ),
}


def _with_leg_vehicle(f):
    with as_owner():
        Leg.objects.filter(pk=f.core_leg.pk).update(vehicle=f.vehicle)
    return True


MATRIX = {
    "check_plate":                       (T, T, T, T, F, F, F),
    "check_plate:hidden_vehicle":        (F, T, F, F, F, F, F),
    "replace_ownership":                 (T, T, F, F, F, F, F),
    "replace_ownership:kid_vehicle":     (T, F, F, F, F, F, F),
    "replace_ownership:hidden_vehicle":  (F, T, F, F, F, F, F),
    "replace_ownership:private_person":  (F, T, F, F, F, F, F),
    "set_owner_row_to_private_person":   (F, T, F, F, F, F, F),
    "merge:carol_entered_into_vehicle":  (T, T, F, F, F, F, F),
    "merge:kid_into_vehicle":            (T, F, F, F, F, F, F),
    "merge:hidden_into_vehicle":         (F, T, F, F, F, F, F),
    "delete_unused_vehicle":             (F, T, F, F, F, F, F),
    "delete_vehicle_a_leg_uses":         (F, F, F, F, F, F, F),
    "read_plate:hidden_vehicle":         (F, T, F, F, F, F, F),
}  # fmt: skip


def test_every_action_has_a_matrix_row():
    assert set(ACTIONS) == set(MATRIX)


@pytest.mark.parametrize(
    ("action", "actor_name", "expected"),
    [
        pytest.param(action, actor, expected, id=f"{action}-{actor}")
        for action, row in MATRIX.items()
        for actor, expected in zip(ACTORS, row, strict=True)
    ],
)
def test_vehicle_matrix(scenario, action, actor_name, expected):
    f = scenario
    actor = getattr(f, actor_name)
    sql_probe, policy_probe = ACTIONS[action]
    set_context(actor.pk if actor else None)
    assert bool(sql_probe(f, actor)) is expected, f"SQL/RLS layer: {action} by {actor_name}"
    if policy_probe is not None:
        user = actor if actor else AnonymousUser()
        if actor is not None:
            with as_owner():
                user.refresh_from_db()
        assert bool(policy_probe(f, user)) is expected, f"policy layer: {action} by {actor_name}"


# --- Through the API ---------------------------------------------------------------------------


def _v(vehicle, suffix=""):
    return lambda f: f"{API}/vehicles/{getattr(f, vehicle).pk}{suffix}"


NEW = {"make": "Synthetic", "model": "Wagon", "year": 2015}

CASES = {
    "list": ("GET", lambda f: f"{API}/vehicles", None, (200, 200, 200, 200, 200, *R)),
    "get": ("GET", _v("vehicle"), None, (200, 200, 200, 200, 200, *R)),
    "get:hidden": ("GET", _v("hidden_vehicle"), None, (404, 200, 404, 404, 404, *R)),
    "get:missing": ("GET", lambda f: f"{API}/vehicles/999999", None, (404, 404, 404, 404, 404, *R)),
    "create": ("POST", lambda f: f"{API}/vehicles", lambda f: NEW, (201, 201, 201, 201, 403, *R)),
    "create:owned_by_kid": (
        "POST", lambda f: f"{API}/vehicles",
        lambda f: {**NEW, "ownership": _owned_by(f.kid.pk)},
        (201, 201, 201, 201, 403, *R),  # Kid is family-visible
    ),
    "create:owned_by_private_person": (
        "POST", lambda f: f"{API}/vehicles",
        lambda f: {**NEW, "ownership": _owned_by(f.alices_private_person.pk)},
        (422, 201, 422, 422, 403, *R),
    ),
    "create:overlapping_owners": (
        "POST", lambda f: f"{API}/vehicles",
        lambda f: {**NEW, "ownership": [
            {"owner_person_id": f.kid.pk, "valid_to": "2020-01-01"},
            {"outside_owner_name": "Synthetic Motors", "outside_owner_kind": "dealer",
             "valid_from": "2019-06-01"},
        ]},
        (422, 422, 422, 422, 403, *R),
    ),
    "rental": (
        "POST", lambda f: f"{API}/vehicles/quick-rental",
        lambda f: {"company": "Synthetic Rentals", "valid_from": "2024-05-01",
                   "valid_to": "2024-05-05"},
        (201, 201, 201, 201, 403, *R),
    ),
    "edit": ("PATCH", _v("vehicle"), lambda f: {"color": "red"}, (200, 200, 403, 403, 403, *R)),
    "edit:hidden": (
        "PATCH", _v("hidden_vehicle"), lambda f: {"color": "red"}, (404, 200, 404, 404, 404, *R)
    ),
    "edit:kid_vehicle": (
        "PATCH", _v("kid_vehicle"), lambda f: {"color": "red"}, (200, 403, 403, 403, 403, *R)
    ),
    "edit:plate": (
        "PATCH", _v("vehicle"), lambda f: {"plate": "SYN 5678"}, (403, 200, 403, 403, 403, *R)
    ),
    "ownership": (
        "PUT", _v("vehicle", "/ownership"), lambda f: {"periods": _owned_by(f.alice.person_id)},
        (200, 200, 403, 403, 403, *R),
    ),
    "ownership:kid_vehicle": (
        "PUT", _v("kid_vehicle", "/ownership"), lambda f: {"periods": _owned_by(f.kid.pk)},
        (200, 403, 403, 403, 403, *R),
    ),
    "ownership:hidden": (
        "PUT", _v("hidden_vehicle", "/ownership"),
        lambda f: {"periods": _owned_by(f.alice.person_id)},
        (404, 200, 404, 404, 404, *R),
    ),
    "ownership:gap": (
        "PUT", _v("vehicle", "/ownership"),
        lambda f: {"periods": [
            {"owner_person_id": f.alice.person_id, "valid_to": "2020-01-01"},
            {"outside_owner_name": "Synthetic Motors", "valid_from": "2020-02-01"},
        ]},
        (422, 422, 403, 403, 403, *R),
    ),
    "delete:unused": ("DELETE", _v("carol_entered_vehicle"), None, (403, 204, 403, 403, 403, *R)),
    "delete:hidden": ("DELETE", _v("hidden_vehicle"), None, (404, 204, 404, 404, 404, *R)),
    "match": (
        "GET", lambda f: f"{API}/vehicles/match?nickname=car", None,
        (200, 200, 200, 200, 200, *R),
    ),
    "match:plate": (
        "GET", lambda f: f"{API}/vehicles/match?nickname=car&plate_last4=1234", None,
        (200, 200, 200, 200, 403, *R),
    ),
    "match:nothing_described": (
        "GET", lambda f: f"{API}/vehicles/match?plate_last4=1234", None,
        (422, 422, 422, 422, 422, *R),
    ),
    "merge:carol_entered_into_vehicle": (
        "POST", lambda f: f"{API}/vehicles/merge",
        lambda f: {"source_id": f.carol_entered_vehicle.pk, "target_id": f.vehicle.pk},
        (200, 200, 403, 403, 403, *R),
    ),
    "merge:kid_into_vehicle": (
        "POST", lambda f: f"{API}/vehicles/merge",
        lambda f: {"source_id": f.kid_vehicle.pk, "target_id": f.vehicle.pk},
        (200, 403, 403, 403, 403, *R),
    ),
    "merge:hidden_into_vehicle": (
        "POST", lambda f: f"{API}/vehicles/merge",
        lambda f: {"source_id": f.hidden_vehicle.pk, "target_id": f.vehicle.pk},
        (404, 200, 404, 404, 404, *R),
    ),
    "merge:into_itself": (
        "POST", lambda f: f"{API}/vehicles/merge",
        lambda f: {"source_id": f.vehicle.pk, "target_id": f.vehicle.pk},
        (422, 422, 403, 403, 403, *R),
    ),
}  # fmt: skip


@pytest.mark.parametrize(
    ("name", "actor", "expected"),
    [
        pytest.param(name, actor, status, id=f"{name}-{actor}")
        for name, (_, _, _, row) in CASES.items()
        for actor, status in zip(ACTORS, row, strict=True)
    ],
)
def test_vehicle_api(client, scenario, name, actor, expected):
    f = scenario
    method, path, body, _ = CASES[name]
    response = call(as_actor(client, f, actor), method, path(f), body(f) if body else None)
    assert response.status_code == expected, response.content[:300]


def _get(client, f, actor, path):
    response = call(as_actor(client, f, actor), "GET", path)
    assert response.status_code == 200, response.content[:300]
    return response.json()


def test_plate_and_vin_only_for_the_managing_user(client, scenario):
    f = scenario
    for actor in ("admin", "bob", "carol", "victor"):
        body = _get(client, f, actor, f"{API}/vehicles/{f.vehicle.pk}")
        assert body["plate"] is None and body["vin"] is None and body["plate_last4"] is None
        assert "SYN1234" not in json.dumps(body)
        listed = _get(client, f, actor, f"{API}/vehicles")
        assert "SYN1234" not in json.dumps(listed)
    body = _get(client, f, "alice", f"{API}/vehicles/{f.vehicle.pk}")
    assert body["plate"] == "SYN1234" and body["manages"] and body["can_delete"]


def test_hidden_vehicles_are_listed_only_for_their_managing_user(client, scenario):
    f = scenario
    for actor in ("admin", "bob", "carol", "victor"):
        ids = {v["id"] for v in _get(client, f, actor, f"{API}/vehicles")}
        assert f.vehicle.pk in ids and f.hidden_vehicle.pk not in ids
    ids = {v["id"] for v in _get(client, f, "alice", f"{API}/vehicles")}
    assert f.hidden_vehicle.pk in ids


# --- "Is it this one?" never discloses --------------------------------------------------------


def test_plate_check_answers_only_yes_or_no(client, scenario):
    f = scenario
    rows = _get(client, f, "carol", f"{API}/vehicles/match?nickname=Alice&plate_last4=1234")
    assert [(r["vehicle"]["id"], r["plate_matches"]) for r in rows] == [(f.vehicle.pk, True)]
    assert "SYN1234" not in json.dumps(rows) and "1234" not in json.dumps(rows[0]["vehicle"])
    rows = _get(client, f, "carol", f"{API}/vehicles/match?nickname=Alice&plate_last4=syn-1235")
    assert rows[0]["plate_matches"] is False
    rows = _get(client, f, "carol", f"{API}/vehicles/match?nickname=Alice")
    assert rows[0]["plate_matches"] is None


def test_plate_check_as_travel_app_reveals_nothing(scenario):
    """As the runtime role: Carol can't read any plate row, and the function answers false for
    a hidden vehicle with the right plate, a missing id, an empty or wild-card guess."""
    f = scenario
    with as_owner():
        VehiclePrivate.objects.create(vehicle=f.hidden_vehicle, plate="SYN9876", plate_last4="9876")
    set_context(f.carol.pk)
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_user")
        assert cursor.fetchone()[0] == "travel_app"
        cursor.execute("SELECT count(*) FROM vehicles_vehicleprivate")
        assert cursor.fetchone()[0] == 0
        for vehicle_id, guess in (
            (f.hidden_vehicle.pk, "9876"),
            (999_999, "1234"),
            (f.vehicle.pk, ""),
            (f.vehicle.pk, "%"),
            (f.vehicle.pk, "_234"),
            (f.vehicle.pk, "SYN1234"),  # the full plate is longer than four characters
        ):
            cursor.execute("SELECT app.vehicle_plate_matches(%s, %s)", [vehicle_id, guess])
            assert cursor.fetchone()[0] is False, (vehicle_id, guess)
        cursor.execute("SELECT app.vehicle_plate_matches(%s, %s)", [f.vehicle.pk, "1234"])
        assert cursor.fetchone()[0] is True
    # A hidden vehicle never shows up as a candidate either.
    rows_for = [v.pk for v in Vehicle.objects.filter(nickname="Hidden")]
    assert rows_for == []


def test_plate_check_is_rate_limited(client, scenario):
    f = scenario
    as_actor(client, f, "bob")
    path = f"{API}/vehicles/match?nickname=Alice&plate_last4="
    for n in range(20):
        assert call(client, "GET", f"{path}{n:04d}").status_code == 200
    refused = call(client, "GET", f"{path}1234")
    assert refused.status_code == 429
    assert "Retry-After" in refused
    # Describing without a guess isn't limited.
    assert call(client, "GET", f"{API}/vehicles/match?nickname=Alice").status_code == 200


# --- Exactly one owner at any time -----------------------------------------------------------


def test_database_refuses_overlapping_owners(scenario):
    f = scenario
    with as_owner():
        assert not _rolled_back(
            lambda: VehicleOwnership.objects.create(
                vehicle=f.vehicle,
                outside_owner_name="Synthetic Motors",
                valid_from=dt.date(2020, 1, 1),
                created_by=f.alice,
            )
        )


def test_database_refuses_gaps_and_owner_less_vehicles(scenario):
    f = scenario

    def gap():
        VehicleOwnership.objects.filter(vehicle=f.vehicle).update(valid_to=dt.date(2020, 1, 1))
        VehicleOwnership.objects.create(
            vehicle=f.vehicle,
            outside_owner_name="Synthetic Motors",
            valid_from=dt.date(2020, 3, 1),
            created_by=f.alice,
        )
        _sql("SELECT 1", [])
        return True

    def owner_less():
        Vehicle.objects.create(nickname="Nobody's", created_by=f.alice)
        _sql("SELECT 1", [])
        return True

    with as_owner():
        assert not _rolled_back(gap)
        assert not _rolled_back(owner_less)


def test_ownership_history_round_trip_and_handover(client, scenario):
    """Selling a car: the history is replaced as a whole. Recording a family member with an
    account as today's owner is refused (D-360: they accept a transfer offer instead); selling
    it to an outside owner leaves it with its creator."""
    f = scenario
    as_actor(client, f, "alice")
    path = f"{API}/vehicles/{f.vehicle.pk}/ownership"
    periods = [
        {"owner_person_id": f.alice.person_id, "valid_to": "2022-06-01"},
        {"owner_person_id": f.carol.person_id, "valid_from": "2022-06-01"},
    ]
    response = call(client, "PUT", path, {"periods": periods})
    assert response.status_code == 422, response.content[:300]
    assert "transfer offer" in response.json()["detail"]
    periods[1] = {
        "outside_owner_name": "Synthetic dealer",
        "outside_owner_kind": "dealer",
        "valid_from": "2022-06-01",
    }
    response = call(client, "PUT", path, {"periods": periods})
    assert response.status_code == 200, response.content[:300]
    body = response.json()
    assert body["ownership"][0]["owner_person"]["display_name"] == "Alice"
    assert body["manages"] is True and body["plate"] == "SYN1234"
    carol = _get(client, f, "carol", f"{API}/vehicles/{f.vehicle.pk}")
    assert carol["manages"] is False and carol["plate"] is None


# --- Merge -----------------------------------------------------------------------------------


def test_merge_moves_every_leg_and_earlier_merges(client, scenario):
    """Alice merges a duplicate that legs on Bob's contributed leg and on the Admin's private
    trip name (trips she can't see): every leg moves, the duplicate keeps `merged_into`, an
    earlier merge into it is repointed, and the audit log records it."""
    f = scenario
    with as_owner():
        dup = Vehicle.objects.create(nickname="Duplicate", created_by=f.alice)
        VehicleOwnership.objects.create(
            vehicle=dup, owner_person=f.alice.person, created_by=f.alice
        )
        VehiclePrivate.objects.create(vehicle=dup, vin="SYNTHETICVIN00001")
        older = Vehicle.objects.create(nickname="Older dup", created_by=f.alice, merged_into=dup)
        VehicleOwnership.objects.create(
            vehicle=older, owner_person=f.alice.person, created_by=f.alice
        )
        admin_leg = Leg.objects.create(
            trip=f.admin_private_trip, sequence=1, mode="drive", author=f.admin, vehicle=dup
        )
        Leg.objects.filter(pk=f.bob_leg.pk).update(vehicle=dup)
    as_actor(client, f, "alice")
    response = call(
        client, "POST", f"{API}/vehicles/merge",
        {"source_id": dup.pk, "target_id": f.vehicle.pk},
    )  # fmt: skip
    assert response.status_code == 200, response.content[:300]
    assert "legs_moved" not in response.content.decode()  # nothing about others' trips
    assert response.json()["vin"] == "SYNTHETICVIN00001"  # one manager: blanks filled
    assert response.json()["plate"] == "SYN1234"  # the target's own plate kept
    with as_owner():
        assert set(Leg.objects.filter(vehicle=f.vehicle).values_list("pk", flat=True)) == {
            admin_leg.pk,
            f.bob_leg.pk,
        }
        assert not Leg.objects.filter(vehicle=dup).exists()
        assert Vehicle.objects.get(pk=dup.pk).merged_into_id == f.vehicle.pk
        assert Vehicle.objects.get(pk=older.pk).merged_into_id == f.vehicle.pk
        log = AuditLog.objects.get(action="vehicle_merge")
        assert log.actor_id == f.alice.pk
        assert sorted(log.details["legs_moved"]) == sorted([admin_leg.pk, f.bob_leg.pk])
    listed = {v["id"] for v in _get(client, f, "alice", f"{API}/vehicles")}
    assert dup.pk not in listed and older.pk not in listed
    assert _get(client, f, "alice", f"{API}/vehicles/{dup.pk}")["merged_into"] == f.vehicle.pk
    # Merged once is final.
    again = call(
        client, "POST", f"{API}/vehicles/merge", {"source_id": dup.pk, "target_id": f.vehicle.pk}
    )
    assert again.status_code == 409
    # A leg still sent with the duplicate gets the vehicle it was merged into.
    leg = call(client, "PATCH", f"{API}/legs/{f.core_leg.pk}", {"vehicle_id": dup.pk})
    assert leg.status_code == 200, leg.content[:300]
    assert leg.json()["vehicle"]["id"] == f.vehicle.pk


def test_merge_can_take_the_duplicates_ownership_history(client, scenario):
    f = scenario
    with as_owner():
        dup = Vehicle.objects.create(nickname="Duplicate", created_by=f.alice)
        VehicleOwnership.objects.create(
            vehicle=dup, outside_owner_name="Synthetic Motors", outside_owner_kind="dealer",
            valid_to=dt.date(2019, 1, 1), created_by=f.alice,
        )  # fmt: skip
        VehicleOwnership.objects.create(
            vehicle=dup, owner_person=f.alice.person, valid_from=dt.date(2019, 1, 1),
            created_by=f.alice,
        )  # fmt: skip
    as_actor(client, f, "alice")
    body = call(
        client, "POST", f"{API}/vehicles/merge",
        {"source_id": dup.pk, "target_id": f.vehicle.pk, "use_source_ownership": True},
    ).json()  # fmt: skip
    assert [(p["outside_owner_name"], p["valid_from"]) for p in body["ownership"]] == [
        ("Synthetic Motors", None),
        ("", "2019-01-01"),
    ]
    with as_owner():
        log = AuditLog.objects.get(action="vehicle_merge")
        assert len(log.details["replaced_ownership"]) == 1  # the target's old history, kept


def test_merge_never_copies_a_plate_across_managers(client, scenario):
    """The Admin merges Kid's bike (theirs) into Alice's car: Alice's plate stays hers and the
    bike's private row is not copied into a vehicle another account manages."""
    f = scenario
    with as_owner():
        VehiclePrivate.objects.create(vehicle=f.kid_vehicle, vin="SYNTHETICKIDVIN01")
    as_actor(client, f, "admin")
    response = call(
        client, "POST", f"{API}/vehicles/merge",
        {"source_id": f.kid_vehicle.pk, "target_id": f.vehicle.pk},
    )  # fmt: skip
    assert response.status_code == 200
    assert response.json()["vin"] is None  # the Admin doesn't manage the target
    with as_owner():
        assert VehiclePrivate.objects.get(vehicle=f.vehicle).vin == ""


def test_a_vehicle_in_use_cannot_be_deleted(client, scenario):
    f = scenario
    with as_owner():
        Leg.objects.filter(pk=f.core_leg.pk).update(vehicle=f.vehicle)
    response = call(as_actor(client, f, "alice"), "DELETE", f"{API}/vehicles/{f.vehicle.pk}")
    assert response.status_code == 409
    with as_owner():
        assert Leg.objects.get(pk=f.core_leg.pk).vehicle_id == f.vehicle.pk


# --- Distance statistics: merged vehicles fold, hidden ones stay unnamed ---------------------


def _distance_rows(client, f, actor, person):
    body = _get(client, f, actor, f"{API}/stats/distances?person_id={person.pk}")
    return {(r["vehicle_id"], r["name"]): r["legs"] for r in body["by_vehicle"]}


def test_stats_fold_merged_vehicles_and_keep_hidden_ones_unnamed(client, scenario):
    f = scenario
    with as_owner():
        dup = Vehicle.objects.create(
            nickname="Duplicate", created_by=f.alice, merged_into=f.vehicle
        )
        VehicleOwnership.objects.create(
            vehicle=dup, owner_person=f.alice.person, created_by=f.alice
        )
        trip = f.trips["family"]
        trip.status = "confirmed"
        trip.save(update_fields=["status"])
        Leg.objects.filter(pk=f.core_leg.pk).update(vehicle=dup)
        second = Leg.objects.create(
            trip=trip, sequence=3, mode="drive", author=f.alice, vehicle=f.hidden_vehicle,
            current_route=None,
        )  # fmt: skip
        route = RouteFactory(leg=second, created_by=f.alice, length_m=1000)
        Leg.objects.filter(pk=second.pk).update(current_route=route)
        Leg.objects.filter(pk=f.core_leg.pk).update(current_route=f.route)
    bob = _distance_rows(client, f, "bob", f.bob.person)
    assert bob == {(f.vehicle.pk, "Alice's car"): 1, (None, "Vehicles you can't see"): 1}
    assert "Hidden" not in json.dumps(
        _get(client, f, "bob", f"{API}/stats/distances?person_id={f.bob.person.pk}")
    )
    alice_view = _distance_rows(client, f, "alice", f.bob.person)
    assert alice_view == {(f.vehicle.pk, "Alice's car"): 1, (f.hidden_vehicle.pk, "Hidden"): 1}
