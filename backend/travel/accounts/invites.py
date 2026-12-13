"""Personal invite links and QR codes (auth.md §7.3, work-order item 37).

The Admin makes an invite for one person (a name, optionally an email address and how they
know the family, an expiry); the link `/invite/<token>` opens the request form filled in with
those. Sending it redeems the invite and the request is approved in the worker as the Admin who
made it (`decision_source = invite`), like an allowlisted address: the Admin vouched for that
person in advance.

- The token (`inv_…`, 256 bits) is shown once, in the answer that creates it; only its SHA-256
  is stored. Single use (marked used together with storing the request, one request per invite
  in the database), expiring, revocable while unused (revoking deletes it; audited).
- An invite that names an email address fixes it: the request uses that address whatever the
  form sends, so a forwarded link can't be turned into an account for someone else's address.
- The anonymous side runs in the `public_form` RLS context (accounts migration 0008): it can
  read invites and mark an unused, unexpired one used, nothing more.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import secrets
from dataclasses import dataclass

from django.conf import settings
from django.db import connection
from django.utils import timezone

from travel.core.rls import set_context

from .models import AuditLog, Invite

PREFIX = "inv_"
PATH = "/invite/{token}"


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def looks_like_token(token: str) -> bool:
    return token.startswith(PREFIX) and 20 <= len(token) <= 80


@dataclass(frozen=True)
class NewInvite:
    invite: Invite
    token: str  # shown once

    @property
    def path(self) -> str:
        return PATH.format(token=self.token)


def status(invite: Invite, now: dt.datetime | None = None) -> str:
    if invite.used_at is not None:
        return "used"
    if invite.expires_at <= (now or timezone.now()):
        return "expired"
    return "open"


def create(admin_id: int, *, name: str, email: str, relationship: str, days: int) -> NewInvite:
    """As the Admin (row-level security lets only the Admin write invites)."""
    token = PREFIX + secrets.token_urlsafe(32)
    invite = Invite.objects.create(
        token_hash=token_hash(token),
        name=name,
        email=email.strip().lower(),
        relationship=relationship,
        created_by_id=admin_id,
        expires_at=timezone.now() + dt.timedelta(days=days),
    )
    AuditLog.objects.create(
        actor_id=admin_id,
        action="invite.create",
        object_type="invite",
        object_id=str(invite.pk),
        details={"days": days},
    )
    return NewInvite(invite, token)


class Used(Exception):
    """A used invite is kept, for the record of how its request came in."""


def revoke(admin_id: int, invite: Invite) -> None:
    if invite.used_at is not None:
        raise Used
    invite_id = invite.pk
    invite.delete()
    AuditLog.objects.create(
        actor_id=admin_id, action="invite.revoke", object_type="invite", object_id=str(invite_id)
    )


# --- The anonymous side (`public_form`) ----------------------------------------------------


@dataclass(frozen=True)
class Prefill:
    name: str
    email: str
    relationship: str


def lookup(token: str) -> Prefill | None:
    """What an open invite fills in, or None (unknown, used or expired: all look the same).
    Inside the request's transaction; leaves the RLS context anonymous again."""
    if not looks_like_token(token):
        return None
    set_context(None, ctx="public_form")
    try:
        invite = (
            Invite.objects.filter(
                token_hash=token_hash(token), used_at__isnull=True, expires_at__gt=timezone.now()
            )
            .only("name", "email", "relationship")
            .first()
        )
    finally:
        set_context(None)
    if invite is None:
        return None
    return Prefill(invite.name, invite.email, invite.relationship)


@dataclass(frozen=True)
class Redeemed:
    invite_id: int
    invited_by: int
    email: str  # the invite's address, "" if it named none


def redeem(token: str) -> Redeemed | None:
    """Mark an open invite used, in the `public_form` context, and leave the context set for
    the insert that must follow in the same transaction (`access.submit`). None: not open.
    A plain UPDATE with `now()`: the policy checks `used_at = now()`, the transaction's time."""
    if not looks_like_token(token):
        return None
    set_context(None, ctx="public_form")
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE accounts_invite SET used_at = now() "
            "WHERE token_hash = %s AND used_at IS NULL AND expires_at > now() "
            "RETURNING id, created_by_id, email",
            [token_hash(token)],
        )
        row = cursor.fetchone()
    if row is None:
        set_context(None)
        return None
    return Redeemed(invite_id=row[0], invited_by=row[1], email=row[2])


def default_days() -> int:
    return settings.INVITE_DEFAULT_DAYS
