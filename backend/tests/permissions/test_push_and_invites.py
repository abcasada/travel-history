"""Push subscriptions and personal invites (work-order item 37; permissions.md §6.3 "Push
subscriptions" and "Access requests, allowlist, invites, roles"), for every actor of the
synthetic family (tests/permissions/conftest.py):

1. At the SQL level as `travel_app` (with the policy layer): push subscriptions are each
   account's own (the Admin included); invites are the Admin's; a browser's endpoint moves to
   the account that subscribes with it (`app.release_push_endpoint`).
2. Through the API: `/push/*` for every active account on its own rows; `/admin/invites` for
   the Admin only, a fresh sign-in to create one.
"""

import base64
import datetime as dt
import os

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from django.contrib.auth.models import AnonymousUser
from django.db import connection
from django.utils import timezone

from tests.helpers import as_owner
from tests.permissions.test_access_requests import fresh
from tests.permissions.test_matrix import deletes, inserts, sees, uid, updates
from tests.permissions.test_trips_api import ACTORS, API, as_actor, call
from travel.accounts import invites, webpush
from travel.accounts.admin_api import REAUTH_DETAIL
from travel.accounts.models import AuditLog, Invite, PushSubscription
from travel.core import policy
from travel.core.rls import set_context

pytestmark = pytest.mark.django_db(databases=["default", "ratelimit"])

T, F = True, False
ENDPOINT = "https://fcm.googleapis.com/fcm/send/SYNTHETIC-{name}"


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def browser_keys() -> dict:
    point = (
        ec.generate_private_key(ec.SECP256R1())
        .public_key()
        .public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    )
    return {"p256dh": b64(point), "auth": b64(os.urandom(16))}


def _subscription_of(user) -> PushSubscription:
    with as_owner():
        return PushSubscription.objects.get_or_create(
            endpoint=ENDPOINT.format(name=user.pk), defaults={"user": user, **browser_keys()}
        )[0]


def _invite(f) -> Invite:
    with as_owner():
        return Invite.objects.get_or_create(
            token_hash=invites.token_hash("inv_SYNTHETIC-matrix-invite-000"),
            defaults={
                "name": "Synthetic",
                "created_by": f.admin,
                "expires_at": timezone.now() + dt.timedelta(days=1),
            },
        )[0]


def _release(endpoint: str) -> int:
    with connection.cursor() as cursor:
        cursor.execute("SELECT app.release_push_endpoint(%s)", [endpoint])
        return cursor.fetchone()[0]


def _released_bobs_endpoint(f, a) -> bool:
    row = _subscription_of(f.bob)
    try:
        return _release(row.endpoint) == 1
    finally:
        with as_owner():
            if not PushSubscription.objects.filter(pk=row.pk).exists():
                PushSubscription.objects.create(
                    user=f.bob, endpoint=row.endpoint, p256dh=row.p256dh, auth=row.auth
                )


# name -> (sql probe(f, actor), policy probe(f, user) or None)
ACTIONS = {
    "own_push_subscribe": (
        lambda f, a: inserts(
            lambda: PushSubscription.objects.create(
                user_id=uid(f, a), endpoint=ENDPOINT.format(name="new"), **browser_keys()
            )
        ),
        lambda f, u: policy.can_manage_push_subscriptions(u),
    ),
    "own_push_view": (
        lambda f, a: sees(PushSubscription, _subscription_of(a or f.alice).pk),
        lambda f, u: policy.can_manage_push_subscriptions(u),
    ),
    "own_push_remove": (
        lambda f, a: deletes(PushSubscription, _subscription_of(a or f.alice).pk),
        lambda f, u: policy.can_manage_push_subscriptions(u),
    ),
    # Someone else's subscriptions: nobody, the Admin included.
    "view_bobs_push": (lambda f, a: sees(PushSubscription, _subscription_of(f.bob).pk), None),
    "edit_bobs_push": (
        lambda f, a: updates(PushSubscription, _subscription_of(f.bob).pk, failures=7),
        None,
    ),
    "remove_bobs_push": (
        lambda f, a: deletes(PushSubscription, _subscription_of(f.bob).pk),
        None,
    ),
    "subscribe_for_bob": (
        lambda f, a: inserts(
            lambda: PushSubscription.objects.create(
                user_id=f.bob.pk, endpoint=ENDPOINT.format(name="for-bob"), **browser_keys()
            )
        ),
        None,
    ),
    # Presenting Bob's endpoint (holding his browser) takes it over; Bob himself releases
    # nothing (it is his own).
    "take_over_bobs_endpoint": (_released_bobs_endpoint, None),
    "view_invite": (
        lambda f, a: sees(Invite, _invite(f).pk),
        lambda f, u: policy.can_manage_access(u),
    ),
    "create_invite": (
        lambda f, a: inserts(
            lambda: Invite.objects.create(
                token_hash="a" * 64,
                name="New",
                created_by_id=uid(f, a),
                expires_at=timezone.now() + dt.timedelta(days=1),
            )
        ),
        lambda f, u: policy.can_manage_access(u),
    ),
    "revoke_invite": (
        lambda f, a: deletes(Invite, _invite(f).pk),
        lambda f, u: policy.can_manage_access(u),
    ),
    "mark_invite_used": (
        lambda f, a: updates(Invite, _invite(f).pk, used_at=timezone.now()),
        None,
    ),
}

MATRIX = {
    # admin, alice, bob, carol, victor, ivan, anon
    "own_push_subscribe":      (T, T, T, T, T, F, F),
    "own_push_view":           (T, T, T, T, T, F, F),
    "own_push_remove":         (T, T, T, T, T, F, F),
    "view_bobs_push":          (F, F, T, F, F, F, F),
    "edit_bobs_push":          (F, F, T, F, F, F, F),
    "remove_bobs_push":        (F, F, T, F, F, F, F),
    "subscribe_for_bob":       (F, F, T, F, F, F, F),
    "take_over_bobs_endpoint": (T, T, F, T, T, F, F),
    "view_invite":             (T, F, F, F, F, F, F),
    "create_invite":           (T, F, F, F, F, F, F),
    "revoke_invite":           (T, F, F, F, F, F, F),
    "mark_invite_used":        (T, F, F, F, F, F, F),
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
def test_push_and_invite_matrix(scenario, action, actor_name, expected):
    f = scenario
    actor = getattr(f, actor_name)
    sql_probe, policy_probe = ACTIONS[action]
    set_context(actor.pk if actor else None)
    assert sql_probe(f, actor) is expected, f"SQL/RLS layer: {action} by {actor_name}"
    if policy_probe is not None:
        user = actor if actor else AnonymousUser()
        if actor is not None:
            with as_owner():
                user.refresh_from_db()
        assert bool(policy_probe(f, user)) is expected, f"policy layer: {action} by {actor_name}"


def test_releasing_an_endpoint_is_closed_to_system_contexts(scenario):
    f = scenario
    row = _subscription_of(f.bob)
    for ctx in ("public_form", "jobs", "auth", "ingest"):
        set_context(None, ctx=ctx)
        assert _release(row.endpoint) == 0, ctx
    with as_owner():
        assert PushSubscription.objects.filter(pk=row.pk).exists()


# --- The API -----------------------------------------------------------------------------


@pytest.fixture
def push_on(settings):
    settings.VAPID_PRIVATE_KEY = webpush.generate_private_key()
    settings.NOTIFY_CHANNELS = ["email", "webpush"]
    settings.TRAVEL_PUBLIC_BASE_URL = "https://travel.example.org"
    return settings


def _body(name: str) -> dict:
    return {"endpoint": ENDPOINT.format(name=name), "keys": browser_keys()}


PUSH_CASES = {
    "config": ("GET", lambda f: f"{API}/push/config", None, 200),
    "subscribe": ("POST", lambda f: f"{API}/push/subscriptions", lambda f: _body("api"), 201),
    "unsubscribe": (
        "DELETE", lambda f: f"{API}/push/subscriptions", lambda f: {"endpoint": "https://x"}, 204,
    ),
    "test": ("POST", lambda f: f"{API}/push/test", None, 202),
}  # fmt: skip
# Every active account manages its own; a deactivated account and anonymous callers: 401.
PUSH_STATUS = {"ivan": 401, "anon": 401}


@pytest.mark.parametrize(
    ("case", "actor_name"),
    [pytest.param(case, actor, id=f"{case}-{actor}") for case in PUSH_CASES for actor in ACTORS],
)
def test_push_api(scenario, push_on, client, case, actor_name):
    f = scenario
    method, path, body, status = PUSH_CASES[case]
    actor = getattr(f, actor_name)
    if case == "test" and actor is not None:
        _subscription_of(actor)
    response = call(as_actor(client, f, actor_name), method, path(f), body(f) if body else None)
    expected = PUSH_STATUS.get(actor_name, status)
    assert response.status_code == expected, response.content
    if expected >= 400:
        return
    if case == "config":
        assert response.json()["available"] is True
        assert response.json()["public_key"] == webpush.public_key()
    if case == "subscribe":
        with as_owner():
            row = PushSubscription.objects.get(endpoint=ENDPOINT.format(name="api"))
        assert row.user_id == actor.pk
        assert "endpoint" not in response.json()


def test_subscribing_again_refreshes_and_another_account_takes_the_browser_over(
    scenario, push_on, client
):
    f = scenario
    body = _body("shared-browser")
    alice = as_actor(client, f, "alice")
    assert call(alice, "POST", f"{API}/push/subscriptions", body).status_code == 201
    again = call(alice, "POST", f"{API}/push/subscriptions", {**body, "keys": browser_keys()})
    assert again.status_code == 200 and again.json()["created"] is False
    client.logout()
    bob = as_actor(client, f, "bob")
    assert call(bob, "POST", f"{API}/push/subscriptions", body).status_code == 201
    with as_owner():
        owners = list(
            PushSubscription.objects.filter(endpoint=body["endpoint"]).values_list(
                "user_id", flat=True
            )
        )
    assert owners == [f.bob.pk]


def test_unsubscribing_removes_only_your_own(scenario, push_on, client):
    f = scenario
    bobs = _subscription_of(f.bob)
    alice = as_actor(client, f, "alice")
    response = call(alice, "DELETE", f"{API}/push/subscriptions", {"endpoint": bobs.endpoint})
    assert response.status_code == 204
    with as_owner():
        assert PushSubscription.objects.filter(pk=bobs.pk).exists()


@pytest.mark.parametrize(
    ("change", "detail"),
    [
        ({"endpoint": "https://10.0.0.5/push"}, "not a known push service"),
        ({"endpoint": "http://fcm.googleapis.com/fcm/send/x"}, "not a known push service"),
        ({"keys": {"p256dh": "AAAA", "auth": "AAAA"}}, "not a valid push subscription"),
    ],
)
def test_a_subscription_must_point_at_a_push_service(scenario, push_on, client, change, detail):
    response = call(
        as_actor(client, scenario, "alice"),
        "POST",
        f"{API}/push/subscriptions",
        {**_body("bad"), **change},
    )
    assert response.status_code == 422 and response.json()["detail"] == detail
    with as_owner():
        assert not PushSubscription.objects.filter(user=scenario.alice).exists()


def test_without_vapid_keys_push_is_unavailable(scenario, settings, client):
    settings.VAPID_PRIVATE_KEY = ""
    alice = as_actor(client, scenario, "alice")
    config = call(alice, "GET", f"{API}/push/config").json()
    assert config == {"available": False, "public_key": None, "subscriptions": 0}
    assert call(alice, "POST", f"{API}/push/subscriptions", _body("x")).status_code == 409


def test_devices_per_account_are_limited(scenario, push_on, client):
    push_on.PUSH_MAX_PER_USER = 2
    alice = as_actor(client, scenario, "alice")
    for n in range(2):
        assert call(alice, "POST", f"{API}/push/subscriptions", _body(f"d{n}")).status_code == 201
    assert call(alice, "POST", f"{API}/push/subscriptions", _body("d3")).status_code == 409


def test_the_test_push_needs_a_device_and_is_limited(scenario, push_on, client):
    alice = as_actor(client, scenario, "alice")
    assert call(alice, "POST", f"{API}/push/test").status_code == 409
    _subscription_of(scenario.alice)
    statuses = [call(alice, "POST", f"{API}/push/test").status_code for _ in range(6)]
    assert statuses == [202] * 5 + [429]


# --- The Admin's invites -----------------------------------------------------------------


NEW_INVITE = {"name": "Synthetic Cousin", "email": "Cousin@Example.test", "days": 7}
INVITE_CASES = {
    "list": ("GET", lambda f: f"{API}/admin/invites", None, 200),
    "create": ("POST", lambda f: f"{API}/admin/invites", NEW_INVITE, 201),
    "revoke": ("DELETE", lambda f: f"{API}/admin/invites/{_invite(f).pk}", None, 204),
}
OTHERS = {"alice": 403, "bob": 403, "carol": 403, "victor": 403, "ivan": 401, "anon": 401}


@pytest.mark.parametrize(
    ("case", "actor_name"),
    [pytest.param(case, actor, id=f"{case}-{actor}") for case in INVITE_CASES for actor in ACTORS],
)
def test_invite_api(scenario, client, settings, case, actor_name):
    f = scenario
    settings.TRAVEL_PUBLIC_BASE_URL = "https://travel.example.org"
    method, path, body, admin_status = INVITE_CASES[case]
    target = path(f)
    caller = as_actor(client, f, actor_name)
    if actor_name != "anon":
        fresh(caller)
    response = call(caller, method, target, body)
    expected = admin_status if actor_name == "admin" else OTHERS[actor_name]
    assert response.status_code == expected, response.content
    with as_owner():
        count = Invite.objects.count()
    if actor_name != "admin":
        assert count == (1 if case == "revoke" else 0)
        return
    if case == "create":
        out = response.json()
        assert out["url"].startswith("https://travel.example.org/invite/inv_")
        assert out["qr"].startswith("data:image/svg+xml;base64,")
        assert out["invite"]["email"] == "cousin@example.test"
        assert out["invite"]["status"] == "open"
        token = out["url"].rsplit("/", 1)[1]
        with as_owner():
            row = Invite.objects.get()
            assert row.token_hash == invites.token_hash(token)
            assert AuditLog.objects.filter(action="invite.create", actor=f.admin).exists()
        # The link is shown once: the list never has it.
        listed = call(caller, "GET", f"{API}/admin/invites").json()
        assert token not in str(listed) and "url" not in listed[0]
    if case == "revoke":
        assert count == 0


@pytest.mark.parametrize("seconds_ago", [None, 301])
def test_creating_an_invite_needs_a_fresh_sign_in(scenario, client, seconds_ago):
    caller = as_actor(client, scenario, "admin")
    if seconds_ago is not None:
        fresh(caller, seconds_ago)
    response = call(caller, "POST", f"{API}/admin/invites", NEW_INVITE)
    assert response.status_code == 403 and response.json() == {"detail": REAUTH_DETAIL}
    with as_owner():
        assert not Invite.objects.exists()


def test_invite_input_is_checked(scenario, client, settings):
    settings.INVITE_MAX_DAYS = 60
    caller = fresh(as_actor(client, scenario, "admin"))
    post = lambda body: call(caller, "POST", f"{API}/admin/invites", body)  # noqa: E731
    assert post({"name": "", "days": 7}).status_code == 422
    assert post({"name": "S", "email": "not an address"}).status_code == 422
    assert post({"name": "S", "days": 0}).status_code == 422
    assert post({"name": "S", "days": 61}).status_code == 422
    no_email = post({"name": "S"})
    assert no_email.status_code == 201 and no_email.json()["invite"]["email"] == ""


def test_a_used_invite_cannot_be_revoked_through_the_api(scenario, client):
    f = scenario
    invite = _invite(f)
    with as_owner():
        Invite.objects.filter(pk=invite.pk).update(used_at=timezone.now())
    caller = as_actor(client, f, "admin")
    response = call(caller, "DELETE", f"{API}/admin/invites/{invite.pk}")
    assert response.status_code == 409
    listed = call(caller, "GET", f"{API}/admin/invites").json()
    assert [(i["id"], i["status"]) for i in listed] == [(invite.pk, "used")]


def test_the_admin_session_says_whether_invite_links_work(scenario, client, settings):
    caller = as_actor(client, scenario, "admin")
    settings.TRAVEL_REQUEST_ACCESS = False
    assert call(caller, "GET", f"{API}/admin/session").json()["request_access"] is False
    settings.TRAVEL_REQUEST_ACCESS = True
    assert call(caller, "GET", f"{API}/admin/session").json()["request_access"] is True
