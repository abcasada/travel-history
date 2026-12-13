"""Personal invite links (work-order item 37, auth.md §7.3): `/invite/<token>` fills in the
request form, its post redeems the invite once, the worker approves it as the inviting Admin;
expiry, single use, revocation, the fixed address, the switch and the public host, and what
the anonymous form context may do with invites at the SQL level. The Admin's invite API per
actor is tests/permissions/test_push_and_invites.py."""

import datetime as dt

import pytest
from django.core import mail
from django.db import connection
from django.test import Client
from django.utils import timezone

from tests.factories import UserFactory
from tests.helpers import as_owner
from tests.permissions.test_matrix import _rolled_back, updates
from tests.test_request_access import FORM, PUBLIC, jobs, stored
from travel.accounts import access, invites, turnstile
from travel.accounts.models import AccessRequest, AuditLog, Invite, Role
from travel.accounts.provisioning import StubProvisioner
from travel.core.rls import rls_context, set_context

pytestmark = pytest.mark.django_db(databases=["default", "ratelimit"])


@pytest.fixture(autouse=True)
def _form_on(settings):
    settings.TRAVEL_REQUEST_ACCESS = True
    settings.TURNSTILE_SECRET_KEY = turnstile.ALWAYS_PASS_SECRET
    settings.REQUEST_ACCESS_MIN_SECONDS = 0
    settings.TRAVEL_PUBLIC_BASE_URL = "https://travel.example.org"
    settings.NOTIFY_CHANNELS = ["email"]
    StubProvisioner.calls.clear()


@pytest.fixture
def admin(db):
    with as_owner():
        return UserFactory(role=Role.ADMIN, email="admin@example.test")


def make(admin, *, email="invited@example.test", days=14, **extra) -> invites.NewInvite:
    with rls_context(admin.pk):
        return invites.create(
            admin.pk,
            name=extra.get("name", "Synthetic Invitee"),
            email=email,
            relationship=extra.get("relationship", "SYNTHETIC cousin"),
            days=days,
        )


def invite_row(new: invites.NewInvite) -> Invite:
    with as_owner():
        return Invite.objects.get(pk=new.invite.pk)


def post(new: invites.NewInvite, client=None, **changes):
    data = {k: v for k, v in {**FORM, **changes}.items() if v is not None}
    return (client or Client()).post(new.path, data)


# --- The page ----------------------------------------------------------------------------


def test_the_link_fills_in_the_form(client, admin):
    new = make(admin)
    response = client.get(new.path)
    assert response.status_code == 200
    page = response.content.decode()
    assert "You're invited" in page
    assert 'value="Synthetic Invitee"' in page and 'value="SYNTHETIC cousin"' in page
    assert 'value="invited@example.test"' in page and "disabled" in page
    assert f'action="{new.path}"' in page
    assert 'class="cf-turnstile"' in page and 'name="website"' in page
    assert "https://challenges.cloudflare.com" in response["Content-Security-Policy"]
    assert response["Referrer-Policy"] == "same-origin"  # the token never leaves in a Referer
    assert invite_row(new).used_at is None  # opening it uses nothing


def test_the_token_is_stored_hashed_and_shown_once(admin):
    new = make(admin)
    row = invite_row(new)
    assert new.token.startswith("inv_") and len(new.token) > 40
    assert row.token_hash == invites.token_hash(new.token) != new.token
    with as_owner():
        assert AuditLog.objects.filter(action="invite.create", actor=admin).count() == 1


@pytest.mark.parametrize(
    "token", ["inv_unknown0000000000000000000000000", "x", "inv_", "inv_short", "trk_x"]
)
def test_an_unknown_link_shows_the_gone_page(client, admin, token):
    make(admin)
    response = client.get(f"/invite/{token}")
    assert response.status_code == 404
    assert b"doesn't work any more" in response.content
    assert b'href="/request-access"' in response.content


@pytest.mark.parametrize("method", ["get", "post"])
def test_while_off_invite_links_do_not_exist(client, admin, settings, method):
    new = make(admin)
    settings.TRAVEL_REQUEST_ACCESS = False
    assert getattr(client, method)(new.path, FORM).status_code == 404
    assert invite_row(new).used_at is None


# --- Redeeming ---------------------------------------------------------------------------


def test_sending_redeems_the_invite_and_queues_it_with_the_inviting_admin(client, admin):
    new = make(admin)
    response = post(new, client, email="someone-else@example.test", name="Synthetic Renamed")
    assert response.status_code == 200 and b"Thanks" in response.content
    (request,) = stored()
    # The invite's address, whatever was posted; the name may be corrected.
    assert (request.email, request.name) == ("invited@example.test", "Synthetic Renamed")
    assert request.invite_id == new.invite.pk and request.status == "pending"
    assert invite_row(new).used_at is not None
    assert jobs("accounts.process_access_request") == [
        {"request_id": request.pk, "allowlisted_by": None, "invited_by": admin.pk}
    ]


def test_an_invite_without_an_address_takes_the_posted_one(client, admin):
    new = make(admin, email="")
    page = client.get(new.path).content.decode()
    assert "disabled" not in page
    post(new, client, email="Chosen@Example.test")
    (request,) = stored()
    assert request.email == "chosen@example.test"


def test_an_invite_is_used_once(client, admin):
    new = make(admin)
    assert post(new, client).status_code == 200
    again = post(new, client)
    assert again.status_code == 404 and b"doesn't work any more" in again.content
    assert client.get(new.path).status_code == 404
    assert len(stored()) == 1
    # Redeeming directly fails too (a second post racing the first).
    submission = access.Submission("Synthetic", "x@example.test", "friend", "")
    assert access.submit_invited(submission, new.token, client_ip="192.0.2.1") is None
    assert len(stored()) == 1


def test_an_expired_invite_does_nothing(client, admin):
    new = make(admin)
    with as_owner():
        Invite.objects.filter(pk=new.invite.pk).update(
            expires_at=timezone.now() - dt.timedelta(seconds=1)
        )
    assert client.get(new.path).status_code == 404
    assert post(new, client).status_code == 404
    assert stored() == [] and invite_row(new).used_at is None


def test_a_revoked_invite_does_nothing(client, admin):
    new = make(admin)
    with rls_context(admin.pk):
        invites.revoke(admin.pk, Invite.objects.get(pk=new.invite.pk))
    assert post(new, client).status_code == 404
    assert stored() == []
    with as_owner():
        assert AuditLog.objects.filter(action="invite.revoke").count() == 1


def test_a_used_invite_cannot_be_revoked(client, admin):
    new = make(admin)
    post(new, client)
    with rls_context(admin.pk), pytest.raises(invites.Used):
        invites.revoke(admin.pk, Invite.objects.get(pk=new.invite.pk))


def test_the_honeypot_and_the_robot_check_leave_the_invite_unused(client, admin):
    new = make(admin)
    assert post(new, client, website="https://spam.example").status_code == 200
    failed = post(new, client, **{turnstile.RESPONSE_FIELD: "wrong"})
    assert failed.status_code == 400
    assert stored() == [] and invite_row(new).used_at is None


def test_invalid_input_shows_the_invite_form_again(client, admin):
    new = make(admin)
    response = post(new, client, name="")
    assert response.status_code == 400 and b"You're invited" in response.content
    assert invite_row(new).used_at is None


def test_invite_posts_count_against_the_address_limit(client, admin, settings):
    settings.REQUEST_ACCESS_POSTS_PER_IP = 1
    new = make(admin)
    assert post(make(admin, email="first@example.test"), client).status_code == 200
    assert post(new, client).status_code == 429
    assert invite_row(new).used_at is None


def test_the_token_never_reaches_the_logs(client, admin, caplog):
    new = make(admin)
    client.get(new.path)
    post(new, client)
    secret = new.token.removeprefix("inv_")
    assert secret not in caplog.text


# --- The worker --------------------------------------------------------------------------


def _redeemed(admin) -> AccessRequest:
    new = make(admin)
    post(new)
    (request,) = stored()
    return request


def test_an_invited_request_is_approved_as_the_inviting_admin(admin):
    request = _redeemed(admin)
    assert access.process_new(request.pk, None, admin.pk) == "approved (invite)"
    with as_owner():
        request.refresh_from_db()
    assert request.status == "approved"
    assert (request.decided_by_id, request.decision_source) == (admin.pk, "invite")
    assert [c.email for c in StubProvisioner.calls] == ["invited@example.test"]
    assert [m.subject for m in mail.outbox] == ["Travel History: an invite was used"]
    for private in ("Synthetic", "invited@example.test", "cousin"):
        assert private not in mail.outbox[0].body


def test_an_invite_counts_only_while_its_admin_is_still_admin(admin):
    request = _redeemed(admin)
    with as_owner():
        UserFactory(role=Role.ADMIN, email="other-admin@example.test")
        admin.role = Role.MEMBER
        admin.save()
    assert access.process_new(request.pk, None, admin.pk) == "notified 1"
    with as_owner():
        request.refresh_from_db()
    assert request.status == "pending" and StubProvisioner.calls == []


def test_another_admins_id_does_not_approve_an_invite(admin):
    """The job's `invited_by` must be the invite's author (the request path passes it)."""
    request = _redeemed(admin)
    with as_owner():
        other = UserFactory(role=Role.ADMIN, email="other-admin@example.test")
    assert access.process_new(request.pk, None, other.pk) == "notified 2"
    with as_owner():
        request.refresh_from_db()
    assert request.status == "pending"


# --- Exposure ----------------------------------------------------------------------------


@pytest.fixture
def public(settings):
    settings.TRAVEL_PUBLIC_HOSTS = [PUBLIC]
    settings.ALLOWED_HOSTS = ["localhost", "127.0.0.1", PUBLIC]
    settings.TRAVEL_PUBLIC_SCOPE = "tracker"
    return settings


def test_before_go_live_the_public_host_refuses_invite_links(public, admin):
    new = make(admin)
    browser = Client(HTTP_HOST=PUBLIC)
    for method in (browser.get, browser.post):
        assert method(new.path, FORM, secure=True).status_code == 404
    assert invite_row(new).used_at is None and stored() == []


def test_with_scope_all_the_public_host_serves_invite_links(public, admin):
    public.TRAVEL_PUBLIC_SCOPE = "all"
    new = make(admin)
    browser = Client(HTTP_HOST=PUBLIC)
    assert browser.get(new.path, secure=True).status_code == 200
    assert browser.post(new.path, FORM, secure=True).status_code == 200
    assert len(stored()) == 1


# --- The form context at the SQL level (accounts 0008) -----------------------------------


def _form_insert_naming(invite_id: int) -> bool:
    def insert():
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO accounts_accessrequest (name, email, relationship, note, status, "
                "ip_hash, turnstile_ok, decision_source, provisioner, idp_user_id, invite_id, "
                "created_at) VALUES ('S', 's@example.test', 'x', '', 'pending', '', true, '', "
                "'', '', %s, now())",
                [invite_id],
            )
        return True

    return _rolled_back(insert)


def test_the_form_names_only_an_invite_it_just_redeemed(admin):
    fresh = make(admin)
    old = make(admin)
    with as_owner():
        Invite.objects.filter(pk=old.invite.pk).update(
            used_at=timezone.now() - dt.timedelta(hours=1)
        )
    set_context(None, ctx="public_form")
    assert not _form_insert_naming(fresh.invite.pk)  # unused
    assert not _form_insert_naming(old.invite.pk)  # used earlier, by someone else

    def redeem_then_insert():
        assert invites.redeem(fresh.token) is not None
        set_context(None, ctx="public_form")
        return _form_insert_naming(fresh.invite.pk)

    assert _rolled_back(redeem_then_insert)


def test_one_request_per_invite_in_the_database(admin):
    new = make(admin)
    with as_owner():
        Invite.objects.filter(pk=new.invite.pk).update(used_at=timezone.now())
        AccessRequest.objects.create(
            name="A", email="a@example.test", relationship="x", invite_id=new.invite.pk
        )

        def second():
            AccessRequest.objects.create(
                name="B", email="b@example.test", relationship="x", invite_id=new.invite.pk
            )
            return True

        assert not _rolled_back(second)


def _mark(invite_id: int, sql_set: str) -> bool:
    def run():
        with connection.cursor() as cursor:
            cursor.execute(
                f"UPDATE accounts_invite SET {sql_set} WHERE id = %s",  # noqa: S608
                [invite_id],
            )
            return cursor.rowcount == 1

    return _rolled_back(run)


def test_the_form_context_only_marks_an_open_invite_used(admin):
    new = make(admin)
    expired = make(admin)
    with as_owner():
        Invite.objects.filter(pk=expired.invite.pk).update(
            expires_at=timezone.now() - dt.timedelta(seconds=1)
        )
    set_context(None, ctx="public_form")
    assert _mark(new.invite.pk, "used_at = now()")
    assert not _mark(new.invite.pk, "used_at = now() - interval '1 day'")
    assert not _mark(new.invite.pk, "used_at = now(), email = 'mine@example.test'")
    assert not _mark(new.invite.pk, "expires_at = now() + interval '1 year'")
    assert not _mark(expired.invite.pk, "used_at = now()")
    assert not _rolled_back(lambda: Invite.objects.filter(pk=new.invite.pk).delete()[0] == 1)
    # Not as a signed-in account.
    with as_owner():
        member = UserFactory(email="member@example.test")
    set_context(member.pk, ctx="public_form")
    assert not _mark(new.invite.pk, "used_at = now()")


def test_a_used_invite_stays_used_and_its_token_is_fixed(admin):
    new = make(admin)
    with as_owner():
        Invite.objects.filter(pk=new.invite.pk).update(used_at=timezone.now())
    set_context(admin.pk)
    assert not updates(Invite, new.invite.pk, used_at=None)
    assert not updates(Invite, new.invite.pk, token_hash="0" * 64)
    assert updates(Invite, new.invite.pk, name="Renamed")  # the Admin's own notes may change
