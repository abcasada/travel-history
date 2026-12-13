"""Request access (work-order item 36, auth.md §7.3): the public form, Turnstile, the limits, the
generic answer, the worker's half (allowlist, notifications, the approval email), the
production switches. The Admin's API per actor is tests/permissions/test_access_requests.py."""

import json
import logging

import pytest
import requests
from django.core import mail
from django.db import connection
from django.test import Client

from tests.factories import UserFactory
from tests.helpers import as_owner, load_settings, loaded
from travel.accounts import access, turnstile
from travel.accounts.models import AccessRequest, AllowlistEntry, AuditLog, Role
from travel.accounts.provisioning import StubProvisioner
from travel.core import exposure
from travel.core.rls import rls_context

pytestmark = pytest.mark.django_db(databases=["default", "ratelimit"])

PUBLIC = "travel.example.org"
FORM = {
    "name": "Synthetic Cousin",
    "email": "Cousin@Example.test",
    "relationship": "cousin",
    "note": "SYNTHETIC request",
    turnstile.RESPONSE_FIELD: turnstile.DUMMY_TOKEN,
}


@pytest.fixture(autouse=True)
def _form_on(settings):
    settings.TRAVEL_REQUEST_ACCESS = True
    settings.TURNSTILE_SECRET_KEY = turnstile.ALWAYS_PASS_SECRET
    settings.REQUEST_ACCESS_MIN_SECONDS = 0
    settings.TRAVEL_PUBLIC_BASE_URL = "https://travel.example.org"
    StubProvisioner.calls.clear()


def stored() -> list[AccessRequest]:
    with as_owner():
        return list(AccessRequest.objects.order_by("pk"))


def jobs(name: str) -> list[dict]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT args FROM procrastinate_jobs WHERE task_name = %s ORDER BY id", [name]
        )
        rows = [row[0] for row in cursor.fetchall()]
    return [json.loads(args) if isinstance(args, str) else args for args in rows]


def post(client=None, **changes):
    data = {k: v for k, v in {**FORM, **changes}.items() if v is not None}
    return (client or Client()).post("/request-access", data)


@pytest.fixture
def admin(db):
    with as_owner():
        return UserFactory(role=Role.ADMIN, email="admin@example.test")


# --- The pages -----------------------------------------------------------------------------------


def test_the_landing_page_offers_request_access_while_the_form_is_on(client, settings):
    page = client.get("/").content.decode()
    assert 'href="/request-access"' in page and 'href="/auth/login"' in page
    settings.TRAVEL_REQUEST_ACCESS = False
    page = client.get("/").content.decode()
    assert "/request-access" not in page and 'href="/auth/login"' in page


def test_the_form_page_loads_turnstile_with_its_own_csp(client):
    response = client.get("/request-access")
    assert response.status_code == 200
    page = response.content.decode()
    assert 'class="cf-turnstile" data-sitekey="1x00000000000000000000AA"' in page
    assert "https://challenges.cloudflare.com/turnstile/v0/api.js" in page
    assert 'name="website"' in page  # the honeypot
    csp = response["Content-Security-Policy"]
    assert "script-src 'self' https://challenges.cloudflare.com" in csp
    assert "frame-src https://challenges.cloudflare.com" in csp
    assert "frame-ancestors 'none'" in csp
    # Only this page: the landing page keeps the strict policy.
    assert "challenges.cloudflare.com" not in client.get("/")["Content-Security-Policy"]


@pytest.mark.parametrize("method", ["get", "post"])
def test_while_off_the_form_does_not_exist(client, settings, method):
    settings.TRAVEL_REQUEST_ACCESS = False
    assert getattr(client, method)("/request-access", FORM).status_code == 404
    assert stored() == []


def test_production_has_the_form_off_by_default():
    from tests.test_production import PROD_ENV

    names = ["TRAVEL_REQUEST_ACCESS", "IDENTITY_PROVISIONER"]
    values = loaded(load_settings({**PROD_ENV, "IDENTITY_PROVISIONER": ""}, names))
    assert values == {"TRAVEL_REQUEST_ACCESS": False, "IDENTITY_PROVISIONER": "manual"}
    dev = loaded(load_settings({"IDENTITY_PROVISIONER": ""}, names))
    assert dev == {"TRAVEL_REQUEST_ACCESS": True, "IDENTITY_PROVISIONER": "stub"}


# --- A submission ----------------------------------------------------------------------------


def test_a_request_is_stored_pending_and_queued_by_id_only(client):
    response = post(client)
    assert response.status_code == 200
    assert b"Thanks" in response.content
    (request,) = stored()
    assert (request.name, request.email, request.relationship) == (
        "Synthetic Cousin",
        "cousin@example.test",
        "cousin",
    )
    assert request.status == "pending" and request.turnstile_ok
    assert len(request.ip_hash) == 64 and "127.0.0.1" not in request.ip_hash
    assert jobs("accounts.process_access_request") == [
        {"request_id": request.pk, "allowlisted_by": None}
    ]


def test_an_allowlisted_address_is_queued_with_who_listed_it(client, admin):
    with as_owner():
        AllowlistEntry.objects.create(email="cousin@example.test", created_by=admin)
    post(client)
    (request,) = stored()
    assert request.status == "pending"  # decided in the worker, not while the visitor waits
    assert jobs("accounts.process_access_request") == [
        {"request_id": request.pk, "allowlisted_by": admin.pk}
    ]


def test_every_outcome_answers_the_same_page(client, admin, settings):
    """Nothing in the answer says whether the address is known (auth.md §7.3)."""
    settings.REQUEST_ACCESS_POSTS_PER_IP = 100
    with as_owner():
        AllowlistEntry.objects.create(email="listed@example.test", created_by=admin)
        UserFactory(email="member@example.test")
    answers = {
        "new": post(email="new@example.test"),
        "allowlisted": post(email="listed@example.test"),
        "has an account": post(email="member@example.test"),
        "honeypot": post(email="bot@example.test", website="https://spam.example"),
    }
    for _ in range(3):
        post(email="repeat@example.test")
    answers["over the address's limit"] = post(email="repeat@example.test")
    bodies = {name: (r.status_code, r.content) for name, r in answers.items()}
    assert len(set(bodies.values())) == 1, bodies
    emails = [r.email for r in stored()]
    assert "bot@example.test" not in emails
    assert emails.count("repeat@example.test") == 3


def test_the_honeypot_stores_and_checks_nothing(client, monkeypatch):
    monkeypatch.setattr(turnstile, "verify", lambda token: pytest.fail("checked"))
    assert post(client, website="x").status_code == 200
    assert stored() == []


@pytest.mark.parametrize(
    "changes",
    [
        {"name": ""},
        {"email": "not-an-address"},
        {"relationship": ""},
        {"note": "x" * 2001},
        {"name": "x" * 151},
    ],
)
def test_invalid_input_shows_the_form_again(client, changes):
    response = post(client, **changes)
    assert response.status_code == 400
    assert b'<form method="post" action="/request-access">' in response.content
    assert stored() == []


@pytest.mark.parametrize("token", [None, "", "forged", "x" * 3000])
def test_without_a_good_turnstile_token_nothing_is_stored(client, token):
    response = post(client, **{turnstile.RESPONSE_FIELD: token})
    assert response.status_code == 400
    assert b"couldn&#x27;t confirm you&#x27;re a person" in response.content
    assert stored() == []


def test_the_failing_test_key_fails(client, settings):
    settings.TURNSTILE_SECRET_KEY = "2x0000000000000000000000000000000AA"
    assert post(client).status_code == 400
    assert stored() == []


def test_posts_are_limited_per_address(client, settings):
    settings.REQUEST_ACCESS_POSTS_PER_IP = 2
    assert post(client, email="a@example.test").status_code == 200
    assert post(client, email="b@example.test").status_code == 200
    limited = post(client, email="c@example.test")
    assert limited.status_code == 429
    assert int(limited["Retry-After"]) > 0
    assert [r.email for r in stored()] == ["a@example.test", "b@example.test"]
    # Another address is counted on its own.
    other = Client(REMOTE_ADDR="192.0.2.7")
    assert post(other, email="c@example.test").status_code == 200


def test_the_form_page_is_limited_per_address(client, settings):
    settings.LANDING_RATE_PER_IP = 2
    assert [client.get("/request-access").status_code for _ in range(3)] == [200, 200, 429]


def test_a_large_body_is_refused_before_it_is_read(client):
    response = post(client, note="x" * (17 * 1024))
    assert response.status_code == 413
    assert stored() == []


def test_the_form_needs_its_csrf_token():
    browser = Client(enforce_csrf_checks=True)
    assert post(browser).status_code == 403
    browser.get("/request-access")
    token = browser.cookies["csrftoken"].value
    assert post(browser, csrfmiddlewaretoken=token).status_code == 200
    assert len(stored()) == 1


def test_every_thanks_takes_the_minimum_time(client, settings, monkeypatch):
    settings.REQUEST_ACCESS_MIN_SECONDS = 0.25
    settings.REQUEST_ACCESS_POSTS_PER_IP = 2
    slept = []
    monkeypatch.setattr("travel.accounts.access_views.time.sleep", slept.append)
    post(client, website="bot")
    post(client)
    assert len(slept) == 2
    assert all(0.2 < seconds <= 0.25 for seconds in slept)
    # Refusals that depend only on the visitor aren't held (a flood mustn't tie up workers).
    assert post(client).status_code == 429
    client.get("/request-access")
    assert len(slept) == 2


def test_nothing_from_the_request_reaches_the_logs(client, caplog):
    caplog.set_level(logging.DEBUG)
    post(client)
    text = caplog.text.lower()
    for value in ("synthetic cousin", "cousin@example.test", "synthetic request"):
        assert value not in text


# --- Exposure (D-105): the public host before and after the scope flip ------------------------


@pytest.fixture
def public(settings):
    settings.TRAVEL_PUBLIC_HOSTS = [PUBLIC]
    settings.ALLOWED_HOSTS = ["localhost", "127.0.0.1", PUBLIC]
    settings.TRAVEL_PUBLIC_SCOPE = "tracker"
    return settings


def test_before_go_live_the_public_host_refuses_the_form(public):
    browser = Client(HTTP_HOST=PUBLIC)
    for method in (browser.get, browser.post):
        assert method("/request-access", FORM, secure=True).status_code == 404
    assert stored() == []


def test_with_scope_all_the_public_host_serves_the_form(public):
    public.TRAVEL_PUBLIC_SCOPE = "all"
    browser = Client(HTTP_HOST=PUBLIC)
    assert browser.get("/request-access", secure=True).status_code == 200
    assert b'href="/request-access"' in browser.get("/", secure=True).content
    assert browser.post("/request-access", FORM, secure=True).status_code == 200
    assert len(stored()) == 1
    public.TRAVEL_REQUEST_ACCESS = False
    assert browser.get("/request-access", secure=True).status_code == 404


# --- Turnstile ---------------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self.body


@pytest.fixture
def siteverify(monkeypatch, settings):
    settings.TURNSTILE_SECRET_KEY = "0x-a-real-looking-secret"
    settings.TRAVEL_CANONICAL_HOST = PUBLIC
    sent = []

    def fake_post(url, data, timeout):
        sent.append({"url": url, "data": data, "timeout": timeout})
        return fake_post.answer

    fake_post.answer = FakeResponse({"success": True, "hostname": PUBLIC})
    monkeypatch.setattr(turnstile.requests, "post", fake_post)
    return fake_post, sent


def test_a_real_secret_asks_cloudflare_with_only_the_secret_and_token(siteverify):
    _fake_post, sent = siteverify
    assert turnstile.verify("token-from-the-widget") is True
    assert sent == [
        {
            "url": turnstile.VERIFY_URL,
            "data": {"secret": "0x-a-real-looking-secret", "response": "token-from-the-widget"},
            "timeout": 10.0,
        }
    ]  # no remoteip: the visitor's address stays here (rule 13)


@pytest.mark.parametrize(
    "answer",
    [
        {"success": False},
        {"success": True, "hostname": "other.example"},
        {"success": "true", "hostname": PUBLIC},
        ["not", "a", "dict"],
    ],
)
def test_cloudflare_must_vouch_for_this_site(siteverify, answer):
    fake_post, _sent = siteverify
    fake_post.answer = FakeResponse(answer)
    assert turnstile.verify("token") is False


def test_cloudflare_unreachable_fails_closed(monkeypatch, settings):
    settings.TURNSTILE_SECRET_KEY = "0x-a-real-looking-secret"

    def down(*_args, **_kwargs):
        raise requests.ConnectionError("synthetic outage")

    monkeypatch.setattr(turnstile.requests, "post", down)
    assert turnstile.verify("token") is False


def test_test_secrets_never_reach_the_network(monkeypatch, settings):
    monkeypatch.setattr(turnstile.requests, "post", lambda *a, **k: pytest.fail("network"))
    settings.TURNSTILE_SECRET_KEY = turnstile.ALWAYS_PASS_SECRET
    assert turnstile.verify(turnstile.DUMMY_TOKEN) is True
    assert turnstile.verify("anything-else") is False
    for failing in ("2x0000000000000000000000000000000AA", "3x0000000000000000000000000000000AA"):
        settings.TURNSTILE_SECRET_KEY = failing
        assert turnstile.verify(turnstile.DUMMY_TOKEN) is False


# --- The worker's half ---------------------------------------------------------------------------


def _new_request(email="cousin@example.test") -> AccessRequest:
    with as_owner():
        return AccessRequest.objects.create(
            name="Synthetic Cousin", email=email, relationship="cousin", note="SYNTHETIC"
        )


def test_a_new_request_emails_each_admin_a_link_and_nothing_else(admin):
    with as_owner():
        UserFactory(role=Role.ADMIN, email="second-admin@example.test")
        UserFactory(role=Role.MEMBER, email="member@example.test")
        UserFactory(role=Role.ADMIN, email="gone@example.test", is_active=False)
    request = _new_request()
    assert access.process_new(request.pk, None) == "notified 2"
    assert sorted(m.to[0] for m in mail.outbox) == [
        "admin@example.test",
        "second-admin@example.test",
    ]
    message = mail.outbox[0]
    assert f"https://travel.example.org/app/admin/requests/{request.pk}" in message.body
    for private in ("Synthetic", "cousin", "SYNTHETIC"):
        assert private not in message.body and private not in message.subject


def test_a_repeat_while_one_waits_sends_no_second_email(admin):
    first = _new_request()
    access.process_new(first.pk, None)
    repeat = _new_request()
    assert access.process_new(repeat.pk, None) == "notified 0"
    assert len(mail.outbox) == 1


def test_an_allowlisted_address_is_approved_as_the_admin_who_listed_it(admin):
    with as_owner():
        AllowlistEntry.objects.create(email="cousin@example.test", created_by=admin)
    request = _new_request()
    assert access.process_new(request.pk, admin.pk) == "approved (allowlist)"
    with as_owner():
        request.refresh_from_db()
        actions = list(AuditLog.objects.order_by("pk").values_list("action", "actor_id"))
    assert request.status == "approved"
    assert (request.decided_by_id, request.decision_source) == (admin.pk, "allowlist")
    assert (request.provisioner, request.idp_user_id) == ("stub", f"stub-{request.pk}")
    assert actions == [("provisioner.stub", admin.pk), ("access_request.approve", admin.pk)]
    assert [c.email for c in StubProvisioner.calls] == ["cousin@example.test"]
    assert jobs("accounts.send_approval_email") == [
        {"request_id": request.pk, "admin_id": admin.pk}
    ]
    assert [m.subject for m in mail.outbox] == [
        "Travel History: an allowlisted address asked to join"
    ]


@pytest.mark.parametrize("change", ["demoted", "unlisted"])
def test_the_allowlist_only_counts_while_it_still_holds(admin, change):
    with as_owner():
        entry = AllowlistEntry.objects.create(email="cousin@example.test", created_by=admin)
        other = UserFactory(role=Role.ADMIN, email="other-admin@example.test")
        if change == "demoted":
            admin.role = Role.MEMBER
            admin.save()
        else:
            entry.delete()
    request = _new_request()
    access.process_new(request.pk, admin.pk)
    with as_owner():
        request.refresh_from_db()
    assert request.status == "pending"
    assert StubProvisioner.calls == []
    expected = ["other-admin@example.test"] + (
        [] if change == "demoted" else ["admin@example.test"]
    )
    assert sorted(m.to[0] for m in mail.outbox) == sorted(expected)
    assert other.pk  # the request reached the Admins instead


def test_the_approval_email_tells_them_where_to_sign_in(admin):
    request = _new_request()
    with rls_context(admin.pk):
        access.approve(request, admin.pk, source="admin")
    assert access.send_approval(request.pk, admin.pk) is True
    (message,) = mail.outbox
    assert message.to == ["cousin@example.test"]
    assert "https://travel.example.org" in message.body
    assert "Synthetic" not in message.body


def test_a_failing_mail_server_is_reported_not_raised(admin, monkeypatch, caplog):
    def broken(*_args, **_kwargs):
        raise OSError("synthetic cousin@example.test refused")

    monkeypatch.setattr("travel.accounts.notify.send_mail", broken)
    request = _new_request()
    assert access.process_new(request.pk, None) == "notified 0"
    assert "cousin@example.test" not in caplog.text


# --- Production switches -------------------------------------------------------------------------


def production_conf(**overrides) -> dict:
    from tests.test_production import production_conf as base

    return base(**overrides)


def test_production_with_the_form_off_needs_nothing_more():
    assert exposure.production_problems(production_conf(TRAVEL_REQUEST_ACCESS=False)) == []


@pytest.mark.parametrize(
    ("overrides", "problem"),
    [
        ({"TURNSTILE_SECRET_KEY": "1x0000000000000000000000000000000AA"}, "TURNSTILE_SITE_KEY"),
        ({"TURNSTILE_SECRET_KEY": ""}, "TURNSTILE_SITE_KEY"),
        ({"TURNSTILE_SITE_KEY": ""}, "TURNSTILE_SITE_KEY"),
        ({"SMTP_HOST": ""}, "SMTP_HOST"),
        ({"TRAVEL_PUBLIC_BASE_URL": "http://travel.example.org"}, "TRAVEL_PUBLIC_BASE_URL"),
    ],
)
def test_production_with_the_form_on_needs_real_keys_and_mail(overrides, problem):
    on = {
        "TRAVEL_REQUEST_ACCESS": True,
        "TURNSTILE_SITE_KEY": "0x4AAAAAAA-synthetic",
        "TURNSTILE_SECRET_KEY": "0x4AAAAAAA-synthetic-secret",
        "SMTP_HOST": "smtp.example.test",
        "TRAVEL_PUBLIC_BASE_URL": "https://travel.example.org",
    }
    assert exposure.production_problems(production_conf(**on)) == []
    problems = exposure.production_problems(production_conf(**{**on, **overrides}))
    assert any(problem in p for p in problems), problems


def test_production_refuses_the_stub_provisioner():
    problems = exposure.production_problems(production_conf(IDENTITY_PROVISIONER="stub"))
    assert any("IDENTITY_PROVISIONER" in p for p in problems)
