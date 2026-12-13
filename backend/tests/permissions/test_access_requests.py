"""Request access, the Admin's side (work-order item 36; permissions.md §6.3 "Access requests,
allowlist, invites, roles" and "Account: link to an existing person"), for every actor of the
synthetic family (tests/permissions/conftest.py):

1. At the SQL level as `travel_app` (with the policy layer): who may read and decide requests,
   keep the allowlist and link accounts; what the anonymous form's context may do; that a
   decision is final and the decider's own (accounts migration 0007).
2. Through the API: the Admin only, a fresh sign-in for every decision, nothing on GET, a
   browser session only.
"""

import datetime as dt
import time

import pytest
from django.contrib.auth.models import AnonymousUser
from django.db import connection
from django.test import Client
from django.utils import timezone

from tests.factories import UserFactory
from tests.helpers import as_owner
from tests.permissions.test_matrix import _rolled_back, deletes, inserts, sees, uid, updates
from tests.permissions.test_trips_api import ACTORS, API, as_actor, call
from travel.accounts import access
from travel.accounts.admin_api import REAUTH_DETAIL
from travel.accounts.models import AccessRequest, AllowlistEntry, AuditLog, Person, User
from travel.accounts.provisioning import StubProvisioner
from travel.core import policy
from travel.core.api_auth import OidcBearer
from travel.core.rls import set_context

pytestmark = pytest.mark.django_db

T, F = True, False


def _allowlisted(f):
    with as_owner():
        return AllowlistEntry.objects.get_or_create(
            email="listed@example.test", defaults={"created_by": f.admin}
        )[0]


def _decide(f, a, **extra):
    values = {
        "status": "approved",
        "decided_by_id": uid(f, a),
        "decided_at": timezone.now(),
        "decision_source": "admin",
        **extra,
    }
    return updates(AccessRequest, f.request.pk, **values)


# name -> (sql probe(f, actor), policy probe(f, user) or None)
ACTIONS = {
    "view_request": (
        lambda f, a: sees(AccessRequest, f.request.pk),
        lambda f, u: policy.can_manage_access(u),
    ),
    "approve_request": (lambda f, a: _decide(f, a), lambda f, u: policy.can_manage_access(u)),
    "reject_request": (
        lambda f, a: _decide(f, a, status="rejected"),
        lambda f, u: policy.can_manage_access(u),
    ),
    # Every decision names the deciding account itself (the guard), the Admin's included.
    "approve_in_alices_name": (lambda f, a: _decide(f, a, decided_by_id=f.alice.pk), None),
    "edit_request_content": (
        lambda f, a: updates(AccessRequest, f.request.pk, email="changed@example.test"),
        None,
    ),
    "delete_request": (lambda f, a: deletes(AccessRequest, f.request.pk), None),
    "view_allowlist": (
        lambda f, a: sees(AllowlistEntry, _allowlisted(f).pk),
        lambda f, u: policy.can_manage_access(u),
    ),
    "add_to_allowlist": (
        lambda f, a: inserts(
            lambda: AllowlistEntry.objects.create(email="new@example.test", created_by_id=uid(f, a))
        ),
        lambda f, u: policy.can_manage_access(u),
    ),
    "remove_from_allowlist": (
        lambda f, a: deletes(AllowlistEntry, _allowlisted(f).pk),
        lambda f, u: policy.can_manage_access(u),
    ),
    # Linking someone else's account to an existing person (the onboarding's link).
    "link_alices_account_to_kid": (
        lambda f, a: updates(User, f.alice.pk, person=f.kid.pk),
        lambda f, u: policy.is_admin(u) and policy.can_view_person(u, f.kid),
    ),
}

MATRIX = {
    # admin, alice, bob, carol, victor, ivan, anon
    "view_request":               (T, F, F, F, F, F, F),
    "approve_request":            (T, F, F, F, F, F, F),
    "reject_request":             (T, F, F, F, F, F, F),
    "approve_in_alices_name":     (F, F, F, F, F, F, F),
    "edit_request_content":       (F, F, F, F, F, F, F),
    "delete_request":             (T, F, F, F, F, F, F),
    "view_allowlist":             (T, F, F, F, F, F, F),
    "add_to_allowlist":           (T, F, F, F, F, F, F),
    "remove_from_allowlist":      (T, F, F, F, F, F, F),
    "link_alices_account_to_kid": (T, F, F, F, F, F, F),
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
def test_access_matrix(scenario, action, actor_name, expected):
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


# --- The anonymous form's context (`public_form`) -------------------------------------------


def _form_insert(**values) -> bool:
    row = {
        "name": "Synthetic",
        "email": "form@example.test",
        "relationship": "friend",
        "note": "",
        "status": "pending",
        "ip_hash": "",
        "turnstile_ok": True,
        "decision_source": "",
        "provisioner": "",
        "idp_user_id": "",
        "decided_by_id": None,
        "decided_at": None,
        **values,
    }
    columns = ", ".join(row)
    marks = ", ".join(["%s"] * len(row))

    def insert():
        with connection.cursor() as cursor:
            cursor.execute(
                f"INSERT INTO accounts_accessrequest ({columns}, created_at) "  # noqa: S608
                f"VALUES ({marks}, now())",
                list(row.values()),
            )
        return True

    return _rolled_back(insert)


def test_the_form_context_inserts_only_a_bare_pending_request(scenario):
    f = scenario
    set_context(None, ctx="public_form")
    assert _form_insert()
    assert not _form_insert(status="approved")
    assert not _form_insert(decided_by_id=f.admin.pk)
    assert not _form_insert(decided_at=timezone.now())
    assert not _form_insert(decision_source="allowlist")
    assert not _form_insert(provisioner="stub")
    assert not _form_insert(idp_user_id="stub-1")
    # Not as a signed-in account, and not outside the form's context.
    set_context(f.alice.pk, ctx="public_form")
    assert not _form_insert()
    set_context(None)
    assert not _form_insert()


def test_the_form_context_reads_the_allowlist_and_no_request(scenario):
    f = scenario
    entry = _allowlisted(f)
    set_context(None, ctx="public_form")
    assert sees(AllowlistEntry, entry.pk)
    # (Requests are hidden from it too, except rows written in its own transaction, core
    # migration 0002's `form_returning`; every test runs inside the transaction that built the
    # family, so that can't be shown here.)
    assert not updates(AccessRequest, f.request.pk, note="changed")
    assert not deletes(AllowlistEntry, entry.pk)
    assert not sees(User, f.admin.pk)


def test_submit_stores_through_the_form_context(scenario):
    request_id = access.submit(
        access.Submission("Synthetic Friend", "Friend@Example.test", "friend", ""),
        client_ip="192.0.2.1",
    )
    with as_owner():
        stored = AccessRequest.objects.get(pk=request_id)
    assert (stored.email, stored.status) == ("friend@example.test", "pending")
    with connection.cursor() as cursor:
        cursor.execute("SELECT app.ctx(), app.user_id()")
        assert cursor.fetchone() == ("", None)  # the form's context ends with the insert


# --- A decision is final ---------------------------------------------------------------------


def test_a_decided_request_stays_decided(scenario):
    f = scenario
    set_context(f.admin.pk)
    assert _decide(f, f.admin)
    AccessRequest.objects.filter(pk=f.request.pk).update(
        status="approved",
        decided_by_id=f.admin.pk,
        decided_at=timezone.now(),
        decision_source="admin",
    )
    assert not updates(AccessRequest, f.request.pk, status="pending")
    assert not updates(AccessRequest, f.request.pk, status="rejected")
    assert not updates(AccessRequest, f.request.pk, provisioner="manual")
    assert not updates(AccessRequest, f.request.pk, idp_user_id="other")
    # A pending request carries no decision fields.
    with as_owner():
        other = AccessRequest.objects.create(name="B", email="b@example.test", relationship="x")
    assert not updates(AccessRequest, other.pk, provisioner="stub")
    assert not updates(AccessRequest, other.pk, status="approved", decided_by_id=f.admin.pk)


# --- The API ---------------------------------------------------------------------------------


def fresh(client: Client, seconds_ago: int = 0) -> Client:
    """The session signed in (or re-authenticated) `seconds_ago` (views.callback's auth_at)."""
    with as_owner():
        session = client.session
        session["auth_at"] = int(time.time()) - seconds_ago
        session.save()
    return client


def _new_account(f):
    with as_owner():
        return UserFactory(email="new-member@example.test", display_name="New Member")


API_CASES = {
    "session": ("GET", lambda f: f"{API}/admin/session", None, 200),
    "list": ("GET", lambda f: f"{API}/admin/access-requests", None, 200),
    "list_pending": ("GET", lambda f: f"{API}/admin/access-requests?status=pending", None, 200),
    "detail": ("GET", lambda f: f"{API}/admin/access-requests/{f.request.pk}", None, 200),
    "approve": ("POST", lambda f: f"{API}/admin/access-requests/{f.request.pk}/approve", None, 200),
    "reject": ("POST", lambda f: f"{API}/admin/access-requests/{f.request.pk}/reject", None, 200),
    "allowlist": ("GET", lambda f: f"{API}/admin/allowlist", None, 200),
    "allowlist_add": (
        "POST", lambda f: f"{API}/admin/allowlist", {"email": "Cousin2@Example.test"}, 201,
    ),
    "allowlist_remove": (
        "DELETE", lambda f: f"{API}/admin/allowlist/{_allowlisted(f).pk}", None, 204,
    ),
    "accounts": ("GET", lambda f: f"{API}/admin/users", None, 200),
    "link_person": (
        "PUT",
        lambda f: f"{API}/admin/users/{_new_account(f).pk}/person",
        lambda f: {"person_id": f.kid_without_account.pk},
        200,
    ),
}  # fmt: skip
# Everyone but the Admin: 403 for signed-in family members, 401 for a deactivated account and
# for anonymous callers.
OTHERS = {"alice": 403, "bob": 403, "carol": 403, "victor": 403, "ivan": 401, "anon": 401}


@pytest.fixture
def family(scenario):
    f = scenario
    with as_owner():
        f.kid_without_account = Person.objects.create(display_name="Toddler", created_by=f.admin)
    StubProvisioner.calls.clear()
    return f


@pytest.mark.parametrize(
    ("case", "actor_name"),
    [pytest.param(case, actor, id=f"{case}-{actor}") for case in API_CASES for actor in ACTORS],
)
def test_admin_api(family, client, case, actor_name):
    f = family
    method, path, body, admin_status = API_CASES[case]
    payload = body(f) if callable(body) else body
    caller = as_actor(client, f, actor_name)
    if actor_name != "anon":
        fresh(caller)
    response = call(caller, method, path(f), payload)
    expected = admin_status if actor_name == "admin" else OTHERS[actor_name]
    assert response.status_code == expected, response.content
    with as_owner():
        request = AccessRequest.objects.get(pk=f.request.pk)
    if actor_name != "admin":
        assert request.status == "pending"
        assert StubProvisioner.calls == []
        return
    if case == "approve":
        assert response.json()["status"] == "approved"
        assert (request.decided_by_id, request.decision_source) == (f.admin.pk, "admin")
        assert (request.provisioner, request.idp_user_id) == ("stub", f"stub-{request.pk}")
        assert [c.request_id for c in StubProvisioner.calls] == [request.pk]
        with as_owner():
            actions = set(AuditLog.objects.values_list("action", flat=True))
        assert {"provisioner.stub", "access_request.approve"} <= actions
    if case == "reject":
        assert request.status == "rejected"
        assert StubProvisioner.calls == []
    if case == "link_person":
        assert response.json()["person_name"] == "Toddler"
    if case == "list":
        (row,) = response.json()
        assert row["email"] == "cousin@example.test" and row["has_account"] is False


@pytest.mark.parametrize("seconds_ago", [None, 301, 3600])
@pytest.mark.parametrize("case", ["approve", "reject", "allowlist_add", "link_person"])
def test_every_decision_needs_a_fresh_sign_in(family, client, case, seconds_ago):
    f = family
    method, path, body, _status = API_CASES[case]
    caller = as_actor(client, f, "admin")
    if seconds_ago is not None:
        fresh(caller, seconds_ago)
    response = call(caller, method, path(f), body(f) if callable(body) else body)
    assert response.status_code == 403
    assert response.json() == {"detail": REAUTH_DETAIL}
    with as_owner():
        assert AccessRequest.objects.get(pk=f.request.pk).status == "pending"
        assert not AllowlistEntry.objects.filter(email="cousin2@example.test").exists()
        assert User.objects.filter(person=f.kid_without_account).count() == 0
    assert StubProvisioner.calls == []
    session = call(caller, "GET", f"{API}/admin/session").json()
    assert session["fresh_until"] is None


def test_the_session_says_how_long_a_sign_in_stays_fresh(family, client):
    caller = fresh(as_actor(client, family, "admin"), seconds_ago=100)
    session = call(caller, "GET", f"{API}/admin/session").json()
    assert session["reauth_max_age"] == 300
    remaining = dt.datetime.fromisoformat(session["fresh_until"]) - timezone.now()
    assert 150 < remaining.total_seconds() <= 200


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_get_never_decides(family, client, action):
    f = family
    caller = fresh(as_actor(client, f, "admin"))
    response = caller.get(f"{API}/admin/access-requests/{f.request.pk}/{action}")
    assert response.status_code == 405
    with as_owner():
        assert AccessRequest.objects.get(pk=f.request.pk).status == "pending"
    assert StubProvisioner.calls == []


def test_decisions_need_the_csrf_token(family):
    f = family
    browser = fresh(as_actor(Client(enforce_csrf_checks=True), f, "admin"))
    path = f"{API}/admin/access-requests/{f.request.pk}/approve"
    assert browser.post(path).status_code == 403
    browser.get(f"{API}/me")  # sets the CSRF cookie
    token = browser.cookies["csrftoken"].value
    assert browser.post(path, HTTP_X_CSRFTOKEN=token).status_code == 200


def test_a_bearer_token_is_no_way_in(family, client, monkeypatch):
    """The fresh sign-in lives in the browser session, so the companion's tokens can't decide:
    the admin API doesn't even ask the bearer class."""
    f = family
    asked = []
    monkeypatch.setattr(
        OidcBearer, "authenticate", lambda self, request, token: asked.append(token) or f.admin
    )
    for method, path in (
        ("GET", f"{API}/admin/access-requests"),
        ("POST", f"{API}/admin/access-requests/{f.request.pk}/approve"),
    ):
        response = client.generic(method, path, HTTP_AUTHORIZATION="Bearer x.y.z")
        assert response.status_code == 401, path
    assert asked == []


def test_a_decided_request_answers_409(family, client):
    f = family
    caller = fresh(as_actor(client, f, "admin"))
    path = f"{API}/admin/access-requests/{f.request.pk}"
    assert call(caller, "POST", f"{path}/reject").status_code == 200
    assert call(caller, "POST", f"{path}/approve").status_code == 409
    assert call(caller, "POST", f"{path}/reject").status_code == 409
    assert StubProvisioner.calls == []
    assert call(caller, "GET", f"{API}/admin/access-requests/999999").status_code == 404


def test_the_allowlist_refuses_a_duplicate_in_any_case(family, client):
    caller = fresh(as_actor(client, family, "admin"))
    first = call(caller, "POST", f"{API}/admin/allowlist", {"email": "Dup@Example.test"})
    assert first.status_code == 201 and first.json()["email"] == "dup@example.test"
    again = call(caller, "POST", f"{API}/admin/allowlist", {"email": "dup@EXAMPLE.test"})
    assert again.status_code == 409
    bad = call(caller, "POST", f"{API}/admin/allowlist", {"email": "not an address"})
    assert bad.status_code == 422


def test_linking_refuses_a_linked_account_a_taken_person_or_a_hidden_one(family, client):
    f = family
    caller = fresh(as_actor(client, f, "admin"))
    new = _new_account(f)

    def link(account, person):
        return call(
            caller, "PUT", f"{API}/admin/users/{account.pk}/person", {"person_id": person.pk}
        )

    assert link(f.alice, f.kid_without_account).status_code == 422  # alice has a person
    assert link(new, f.bob.person).status_code == 422  # bob's person has an account
    assert link(new, f.alices_private_person).status_code == 422  # the Admin can't see it
    assert link(new, f.kid_without_account).status_code == 200
    with as_owner():
        assert User.objects.get(pk=new.pk).person_id == f.kid_without_account.pk
        assert AuditLog.objects.filter(action="account.link_person").count() == 1
