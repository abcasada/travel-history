"""Web Push (auth.md §7.5, D-09; work-order item 37): the `webpush` notification channel and
what subscribing needs.

- The server signs each push with its VAPID key (`VAPID_PRIVATE_KEY`; the browser subscribes
  with the matching public key, `public_key()`), and pywebpush encrypts the payload to the
  browser's keys (RFC 8291), so the push service (Google, Mozilla, Apple, Microsoft) carries
  it without reading it.
- Payloads are still minimal (rule 13): the app's name as the title, the message's subject as
  the text and the app path to open. Nothing about who asked; the page fetches the details
  after a sign-in.
- The worker posts to each subscription's endpoint, which the browser chose. Only https
  endpoints at known push services are accepted (`endpoint_allowed`, `PUSH_SERVICE_HOSTS`) and
  redirects are not followed, so a subscription can't point the worker at an internal address.
- A push service's 404 or 410 means the subscription is gone (the browser unsubscribed, the
  app was removed): the row is deleted. Other failures are counted.
- Endpoints are capability URLs: they never reach a log line or an API response.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
from functools import cache
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import requests
from django.conf import settings
from django.db.models import F
from django.utils import timezone

if TYPE_CHECKING:  # notify imports this module for its channel registry
    from .notify import Message

log = logging.getLogger(__name__)

APP_TITLE = "Travel History"
# The push service's answers that mean "this subscription no longer exists".
GONE = frozenset({404, 410})


def b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def b64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


@cache
def _vapid(private_key: str):
    """A pywebpush signer for the configured key (cached per key)."""
    from py_vapid import Vapid02

    return Vapid02.from_raw(private_key.encode())


def _public_key(private_key: str) -> str:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    raw = _vapid(private_key).public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return b64url_encode(raw)


def public_key() -> str | None:
    """The application server key browsers subscribe with (base64url, uncompressed P-256),
    or None without a usable VAPID key."""
    if not settings.VAPID_PRIVATE_KEY:
        return None
    try:
        return _public_key(settings.VAPID_PRIVATE_KEY)
    except (ValueError, TypeError, binascii.Error):
        log.warning("webpush: VAPID_PRIVATE_KEY is not a P-256 key")
        return None


def available() -> bool:
    """Web Push is configured: a usable key and the channel in `NOTIFY_CHANNELS`."""
    return "webpush" in settings.NOTIFY_CHANNELS and public_key() is not None


def generate_private_key() -> str:
    """A new VAPID private key, as `VAPID_PRIVATE_KEY` takes it (the raw scalar, base64url)."""
    from cryptography.hazmat.primitives.asymmetric import ec

    number = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value
    return b64url_encode(number.to_bytes(32, "big"))


def _host_allowed(host: str) -> bool:
    for allowed in settings.PUSH_SERVICE_HOSTS:
        allowed = allowed.lower()
        if allowed.startswith(".") and host.endswith(allowed):
            return True
        if host == allowed:
            return True
    return False


def endpoint_allowed(endpoint: str) -> bool:
    """An https URL at a known push service, on the default port, without credentials."""
    try:
        parts = urlsplit(endpoint)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return (
        parts.scheme == "https"
        and bool(host)
        and parts.username is None
        and parts.password is None
        and port in (None, 443)
        and _host_allowed(host)
    )


def keys_valid(p256dh: str, auth: str) -> bool:
    """The browser's keys: an uncompressed P-256 point and a 16-byte secret (RFC 8291)."""
    try:
        point = b64url_decode(p256dh)
        secret = b64url_decode(auth)
    except (binascii.Error, ValueError):
        return False
    return len(point) == 65 and point[0] == 4 and len(secret) == 16


def payload(message: Message) -> str:
    """What the service worker shows (frontend/public/push-sw.js): a generic title, the
    subject without the app's name, and the path to open. Nothing else from the message."""
    text = message.subject
    prefix = f"{APP_TITLE}: "
    if text.startswith(prefix):
        text = text[len(prefix) :]
        text = text[:1].upper() + text[1:]
    return json.dumps(
        {"title": APP_TITLE, "body": text, "path": message.path or "/app/", "tag": message.path},
        separators=(",", ":"),
    )


def _session() -> requests.Session:
    session = requests.Session()
    session.max_redirects = 0  # a push service answers; it never sends the worker elsewhere
    session.trust_env = False  # no proxy from the environment
    return session


def send_one(subscription, data: str, session: requests.Session) -> str:
    """Post to one subscription. Returns "sent", "gone" (deleted) or "failed"."""
    from pywebpush import WebPushException, webpush

    if not endpoint_allowed(subscription.endpoint):
        subscription.delete()
        return "gone"
    try:
        webpush(
            {
                "endpoint": subscription.endpoint,
                "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
            },
            data=data,
            vapid_private_key=_vapid(settings.VAPID_PRIVATE_KEY),
            vapid_claims={"sub": settings.VAPID_SUBJECT},
            ttl=settings.PUSH_TTL_SECONDS,
            timeout=settings.PUSH_TIMEOUT,
            headers={"Urgency": "high"},
            requests_session=session,
        )
    except WebPushException as error:
        status = error.status_code
        if status in GONE:
            subscription.delete()
            log.info("webpush: subscription %s gone (%s), removed", subscription.pk, status)
            return "gone"
        # The status only: the message quotes the endpoint and the service's answer.
        log.warning("webpush: subscription %s not delivered (%s)", subscription.pk, status)
    except requests.RequestException as error:
        log.warning(
            "webpush: subscription %s unreachable (%s)", subscription.pk, type(error).__name__
        )
    else:
        type(subscription).objects.filter(pk=subscription.pk).update(
            failures=0, last_success_at=timezone.now()
        )
        return "sent"
    type(subscription).objects.filter(pk=subscription.pk).update(failures=F("failures") + 1)
    return "failed"


class WebPushChannel:
    """Sends to every browser the account subscribed, inside that account's RLS context
    (`notify.notify_user`), so it reads only that account's own subscriptions."""

    name = "webpush"

    def send(self, user_id: int, message: Message) -> bool:
        from .models import PushSubscription

        if public_key() is None:
            return False
        subscriptions = list(PushSubscription.objects.filter(user_id=user_id).order_by("pk"))
        if not subscriptions:
            return False
        data = payload(message)
        with _session() as session:
            results = [send_one(s, data, session) for s in subscriptions]
        return "sent" in results
