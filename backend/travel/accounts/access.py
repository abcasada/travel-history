"""Request access: the public form's submissions and the Admin's decisions (auth.md §7.3,
work-order item 36). The views and the admin API call these; the permission rules are row-level
security (core migration 0002, accounts migration 0007) and `policy.can_manage_access`.

- `submit` runs for an anonymous visitor in the `public_form` RLS context: it may look the
  address up in the allowlist and insert one bare pending request, nothing else. Everything
  that differs between addresses (allowlisted or not, a repeat) happens later in the worker
  (`process_new`), so the form's answer is the same, and takes the same time, for all of them.
- `submit_invited` is the same for a personal invite link (item 37, travel.accounts.invites):
  it redeems the invite and stores the request naming it, in one transaction.
- `process_new` runs in the worker: an invited request is approved as the Admin who made the
  invite, an allowlisted address as the Admin who allowlisted it; anything else notifies every
  active Admin.
- `approve` / `reject` run as an Admin, after a fresh sign-in (the API checks it). An approval
  calls the provisioner once and queues the person's email.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac

from travel.core.rls import rls_context, set_context

from . import invites, notify
from .models import AccessRequest, AllowlistEntry, AuditLog, Person, User
from .provisioning import ProvisionRequest, ProvisionResult, get_provisioner

log = logging.getLogger(__name__)

ADMIN_REQUEST_PATH = "/app/admin/requests/{id}"


@dataclass(frozen=True)
class Submission:
    name: str
    email: str
    relationship: str
    note: str


def normalize_email(email: str) -> str:
    return email.strip().lower()


def ip_digest(client_ip: str) -> str:
    """The client's address (a /64 for IPv6, `ratelimit.client_ip`) as an HMAC: lets the Admin
    see that two requests came from one network without storing the address."""
    return salted_hmac("travel.accounts.access.ip", client_ip, algorithm="sha256").hexdigest()


def submit(submission: Submission, *, client_ip: str) -> int:
    """Store a pending request and queue its processing. Called inside the request's
    transaction by an anonymous visitor; leaves the RLS context anonymous again."""
    from .tasks import process_access_request

    email = normalize_email(submission.email)
    set_context(None, ctx="public_form")
    try:
        allowlisted_by = (
            AllowlistEntry.objects.filter(email__iexact=email)
            .values_list("created_by_id", flat=True)
            .first()
        )
        request_id = _insert_pending(submission, email, ip_digest(client_ip))
    finally:
        set_context(None)
    # In the same transaction: no job for a request that wasn't stored.
    process_access_request.defer(request_id=request_id, allowlisted_by=allowlisted_by)
    log.info("access request %s received", request_id)
    return request_id


def submit_invited(submission: Submission, token: str, *, client_ip: str) -> int | None:
    """Redeem the invite and store its request; None if the invite isn't open (nothing stored).
    The invite's own address, if it names one, replaces whatever the form sent."""
    from .tasks import process_access_request

    redeemed = invites.redeem(token)  # sets the form's context
    if redeemed is None:
        return None
    try:
        email = redeemed.email or normalize_email(submission.email)
        request_id = _insert_pending(
            replace(submission, email=email),
            email,
            ip_digest(client_ip),
            invite_id=redeemed.invite_id,
        )
    finally:
        set_context(None)
    process_access_request.defer(
        request_id=request_id, allowlisted_by=None, invited_by=redeemed.invited_by
    )
    log.info("access request %s received (invite)", request_id)
    return request_id


def _insert_pending(
    submission: Submission, email: str, ip_hash: str, *, invite_id: int | None = None
) -> int:
    """A plain INSERT: the ORM's INSERT ... RETURNING would need a SELECT policy that passes
    for the new row, and the form context may read no request (its `form_returning` policy
    can't vouch for a row before it is stored). The id comes from the column's sequence."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT nextval(pg_get_serial_sequence('accounts_accessrequest', 'id'))")
        (request_id,) = cursor.fetchone()
        cursor.execute(
            "INSERT INTO accounts_accessrequest (id, name, email, relationship, note, status, "
            "ip_hash, turnstile_ok, decision_source, provisioner, idp_user_id, invite_id, "
            "created_at) "
            "VALUES (%s, %s, %s, %s, %s, 'pending', %s, true, '', '', '', %s, now())",
            [
                request_id,
                submission.name,
                email,
                submission.relationship,
                submission.note,
                ip_hash,
                invite_id,
            ],
        )
    return request_id


def _provision_request(request: AccessRequest) -> ProvisionRequest:
    return ProvisionRequest(
        request_id=request.pk,
        name=request.name,
        email=request.email,
        group=settings.OIDC_REQUIRED_GROUP,
    )


def _audit(actor: User | int, action: str, request: AccessRequest, **details) -> None:
    actor_id = actor if isinstance(actor, int) else actor.pk
    AuditLog.objects.create(
        actor_id=actor_id,
        action=action,
        object_type="access_request",
        object_id=str(request.pk),
        details=details,
    )


class NotPending(Exception):
    """The request was decided already."""


def approve(request: AccessRequest, admin_id: int, *, source: str) -> ProvisionResult:
    """Approve a pending request as `admin_id` (the caller's RLS context): provision the
    identity, record the decision, audit it and queue the person's email. Raises NotPending,
    or ProvisioningError (nothing recorded; the provider made nothing either)."""
    from .tasks import send_approval_email

    locked = AccessRequest.objects.select_for_update().get(pk=request.pk)
    if locked.status != AccessRequest.Status.PENDING:
        raise NotPending
    result = get_provisioner().provision(_provision_request(locked))
    locked.status = AccessRequest.Status.APPROVED
    locked.decided_by_id = admin_id
    locked.decided_at = timezone.now()
    locked.decision_source = source
    locked.provisioner = result.provisioner
    locked.idp_user_id = result.reference
    locked.save()
    _audit(
        admin_id, "access_request.approve", locked, source=source, provisioner=result.provisioner
    )
    send_approval_email.defer(request_id=locked.pk, admin_id=admin_id)
    request.refresh_from_db()
    return result


def reject(request: AccessRequest, admin_id: int) -> None:
    """No email: the form promised only an answer if Adam can add them."""
    locked = AccessRequest.objects.select_for_update().get(pk=request.pk)
    if locked.status != AccessRequest.Status.PENDING:
        raise NotPending
    locked.status = AccessRequest.Status.REJECTED
    locked.decided_by_id = admin_id
    locked.decided_at = timezone.now()
    locked.decision_source = AccessRequest.Source.ADMIN
    locked.save()
    _audit(admin_id, "access_request.reject", locked)
    request.refresh_from_db()


# --- Worker ------------------------------------------------------------------------------


def new_request_message(request_id: int) -> notify.Message:
    return notify.Message(
        subject="Travel History: a new request to join",
        body=(
            "Someone asked to join Travel History. Open the request to see who it is and to "
            "approve or reject it (you'll be asked to sign in again first)."
        ),
        path=ADMIN_REQUEST_PATH.format(id=request_id),
    )


def auto_approved_message(request_id: int) -> notify.Message:
    return notify.Message(
        subject="Travel History: an allowlisted address asked to join",
        body=(
            "An address on your allowlist asked to join, so the request was approved without "
            "asking you. Open it to see what's next."
        ),
        path=ADMIN_REQUEST_PATH.format(id=request_id),
    )


def invite_used_message(request_id: int) -> notify.Message:
    return notify.Message(
        subject="Travel History: an invite was used",
        body=(
            "Someone used a personal invite link to ask to join, so the request was approved "
            "without asking you. Open it to see what's next."
        ),
        path=ADMIN_REQUEST_PATH.format(id=request_id),
    )


def process_new(request_id: int, allowlisted_by: int | None, invited_by: int | None = None) -> str:
    """The worker's half of a submission. Returns what it did (for the job's result)."""
    if invited_by is not None:
        outcome = _approve_invited(request_id, invited_by)
        if outcome is not None:
            return outcome
    if allowlisted_by is not None:
        outcome = _approve_allowlisted(request_id, allowlisted_by)
        if outcome is not None:
            return outcome

    def message(_admin_id: int) -> notify.Message | None:
        request = AccessRequest.objects.filter(pk=request_id).first()
        if request is None or request.status != AccessRequest.Status.PENDING:
            return None
        # One email per address while it waits: a repeat (up to the per-address limit a day)
        # shows up in the list, without another email.
        earlier = AccessRequest.objects.filter(
            email=request.email, status=AccessRequest.Status.PENDING, pk__lt=request.pk
        )
        return None if earlier.exists() else new_request_message(request_id)

    delivered = notify.notify_admins(message)
    return f"notified {delivered}"


def _approve_allowlisted(request_id: int, admin_id: int) -> str | None:
    """Approve as the Admin who allowlisted the address, if they still are an Admin and the
    address is still on the list. None: not approved (the Admins are told instead)."""

    def still_listed(request: AccessRequest) -> bool:
        return AllowlistEntry.objects.filter(email__iexact=request.email).exists()

    return _approve_as(
        request_id, admin_id, AccessRequest.Source.ALLOWLIST, still_listed, auto_approved_message
    )


def _approve_invited(request_id: int, admin_id: int) -> str | None:
    """Approve as the Admin who made the invite the request redeemed, if they still are an
    Admin. None: not approved (the Admins are told instead)."""
    from .models import Invite

    def their_invite(request: AccessRequest) -> bool:
        return (
            request.invite_id is not None
            and Invite.objects.filter(pk=request.invite_id, created_by_id=admin_id).exists()
        )

    return _approve_as(
        request_id, admin_id, AccessRequest.Source.INVITE, their_invite, invite_used_message
    )


def _approve_as(request_id, admin_id, source, still_valid, make_message) -> str | None:
    from .provisioning import ProvisioningError

    try:
        with rls_context(admin_id):
            request = AccessRequest.objects.filter(pk=request_id).first()
            if request is None or not still_valid(request):
                return None  # no longer an Admin (RLS hides it), or no longer vouched for
            if request.status != AccessRequest.Status.PENDING:
                return "already decided"
            approve(request, admin_id, source=source)
    except ProvisioningError as error:
        log.warning("access request %s: provisioning failed (%s)", request_id, error)
        return None
    notify.notify_admins(
        lambda _admin: (
            make_message(request_id)
            if AccessRequest.objects.filter(pk=request_id).exists()
            else None
        )
    )
    return f"approved ({source})"


def approval_email(request: AccessRequest) -> tuple[str, str]:
    sign_in = notify.absolute_url("/")
    if request.provisioner == "stub":
        setup = "In development there is nothing to set up: sign in at the test provider."
    else:
        setup = (
            "Next you'll get an invitation from Adam's sign-in service to set up your account "
            "with a passkey or an authenticator app."
        )
    body = (
        "Your request to join Travel History was approved.\n\n"
        f"{setup} Then sign in here:\n\n{sign_in}\n"
    )
    return "Travel History: you're in", body


def send_approval(request_id: int, admin_id: int) -> bool:
    """The worker's email to an approved person, read as the deciding Admin."""
    with rls_context(admin_id):
        request = AccessRequest.objects.filter(pk=request_id).first()
        if request is None or request.status != AccessRequest.Status.APPROVED:
            return False
        subject, body = approval_email(request)
        return notify.send_email(request.email, subject, body)


# --- Allowlist and accounts (Admin) -------------------------------------------------------


class Conflict(Exception):
    pass


def add_to_allowlist(admin_id: int, email: str, note: str) -> AllowlistEntry:
    try:
        with transaction.atomic():
            entry = AllowlistEntry.objects.create(
                email=normalize_email(email), note=note, created_by_id=admin_id
            )
    except IntegrityError as error:
        raise Conflict("this address is on the allowlist already") from error
    AuditLog.objects.create(
        actor_id=admin_id, action="allowlist.add", object_type="allowlist", object_id=str(entry.pk)
    )
    return entry


def remove_from_allowlist(admin_id: int, entry: AllowlistEntry) -> None:
    entry_id = entry.pk
    entry.delete()
    AuditLog.objects.create(
        actor_id=admin_id,
        action="allowlist.remove",
        object_type="allowlist",
        object_id=str(entry_id),
    )


def link_account(admin_id: int, account: User, person: Person) -> User:
    """The onboarding's "link to an existing person" (auth.md §7.3): the Admin links a new
    account to the person already on its trips. The guard trigger allows only the Admin to link
    someone else's account (core migration 0002)."""
    if account.person_id is not None:
        raise Conflict("this account is linked to a person already")
    if User.objects.filter(person_id=person.pk).exists():
        raise Conflict("that person has an account already")
    try:
        with transaction.atomic():
            User.objects.filter(pk=account.pk, person__isnull=True).update(person_id=person.pk)
    except IntegrityError as error:
        raise Conflict("that person has an account already") from error
    AuditLog.objects.create(
        actor_id=admin_id,
        action="account.link_person",
        object_type="user",
        object_id=str(account.pk),
        details={"person_id": person.pk},
    )
    account.refresh_from_db()
    return account
