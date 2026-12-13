"""Telling people something happened (auth.md §7.5, D-09; work-order item 36).

A `Channel` delivers a `Message` to one account. Channels are adapters behind one interface,
so a new one (ntfy later) is a class and a `CHANNELS` entry; callers only say who should hear
what. Built: `email` and `webpush` (item 37, travel.accounts.webpush: the account's browsers):

- `notify_user(user_id, message)` sends through every channel in `NOTIFY_CHANNELS`. It must run
  where the account's own rows are readable: the worker wraps it in `rls_context(user_id)`, so a
  channel reads that account's address or push subscriptions under row-level security, as
  the account itself.
- `notify_admins(make_message)` does that for every active Admin, each in their own context
  (`app.job_user_ids`, D-87). `make_message` runs in that context too, so it may read what the
  Admin may read.
- `send_email(to, subject, body)` is for an address with no account yet (an approved request).

Messages carry as little as possible: email passes through a hosted provider (Resend in
production, auth.md §7.4) and pushes through the browser makers' push services, so they say
what happened and link to the app, without names, notes or anything else from the request
(rule 13). A push shows only the subject and opens the path.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from django.conf import settings
from django.core.mail import send_mail
from django.db import connection

from travel.core.rls import rls_context

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Message:
    subject: str
    body: str
    # An app path ("/app/admin/requests/5"): channels make it absolute (email) or open it when
    # the notification is tapped (Web Push).
    path: str = ""


def absolute_url(path: str) -> str:
    """`TRAVEL_PUBLIC_BASE_URL` + path; never derived from a request's Host header."""
    return f"{settings.TRAVEL_PUBLIC_BASE_URL}{path}" if path else settings.TRAVEL_PUBLIC_BASE_URL


class Channel(Protocol):
    name: str

    def send(self, user_id: int, message: Message) -> bool:
        """Deliver to one account, inside that account's RLS context. False if it couldn't."""
        ...


def send_email(to: str, subject: str, body: str) -> bool:
    try:
        send_mail(subject, body, None, [to], fail_silently=False)
    except Exception as error:  # noqa: BLE001 - any delivery failure is reported, never raised
        # The class only: SMTP errors quote addresses.
        log.warning("email: not sent (%s)", type(error).__name__)
        return False
    return True


class EmailChannel:
    name = "email"

    def send(self, user_id: int, message: Message) -> bool:
        from .models import User

        email = User.objects.filter(pk=user_id, is_active=True).values_list("email", flat=True)
        address = email.first()
        if not address:
            return False
        body = message.body
        if message.path:
            body = f"{body}\n\n{absolute_url(message.path)}\n"
        return send_email(address, message.subject, body)


# Here, below `Message`, which webpush imports from this module.
from .webpush import WebPushChannel  # noqa: E402

# "ntfy" may follow (auth.md §7.5).
CHANNELS: dict[str, Channel] = {"email": EmailChannel(), "webpush": WebPushChannel()}


def notify_user(user_id: int, message: Message) -> dict[str, bool]:
    """Send through each configured channel; which ones delivered."""
    results = {}
    for name in settings.NOTIFY_CHANNELS:
        channel = CHANNELS.get(name)
        if channel is None:
            log.warning("notify: unknown channel %s", name)
            continue
        results[name] = channel.send(user_id, message)
    return results


def admin_ids() -> list[int]:
    """Active Admins, as bare ids (`app.job_user_ids` answers only in the `jobs` context)."""
    with rls_context(None, ctx="jobs"), connection.cursor() as cursor:
        cursor.execute("SELECT app.job_user_ids(%s)", [["admin"]])
        return [row[0] for row in cursor.fetchall()]


def notify_admins(make_message: Callable[[int], Message | None]) -> int:
    """Notify every active Admin, each in their own RLS context. `make_message(admin_id)` may
    return None to skip that Admin (e.g. the request is no longer theirs to see). Returns how
    many Admins got the message through at least one channel."""
    delivered = 0
    for admin_id in admin_ids():
        with rls_context(admin_id):
            message = make_message(admin_id)
            if message is not None and any(notify_user(admin_id, message).values()):
                delivered += 1
    return delivered
