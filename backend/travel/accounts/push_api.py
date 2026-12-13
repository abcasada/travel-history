"""Web Push subscriptions, per browser (auth.md §7.5, work-order item 37; matrix §6.3 "Push
subscriptions"):

    GET    /api/v1/push/config           whether Web Push works here, and the key to subscribe with
    POST   /api/v1/push/subscriptions    this browser's subscription (idempotent)
    DELETE /api/v1/push/subscriptions    remove this browser's subscription {endpoint}
    POST   /api/v1/push/test             queue a test notification to your own browsers

Any active account manages its own subscriptions and nobody else's, the Admin included;
row-level security enforces the same (core 0002 `own_all`). The endpoint must be an https URL
at a known push service (the worker posts to it, travel.accounts.webpush). A browser's endpoint
belongs to one account: subscribing takes it over from another account that used this browser
before (accounts 0008, `app.release_push_endpoint`). Endpoints never appear in an answer.
"""

from __future__ import annotations

from typing import Annotated

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from ninja import Router, Schema, Status
from ninja.errors import HttpError
from pydantic import StringConstraints

from travel.core import policy, ratelimit

from . import webpush
from .models import PushSubscription

router = Router(tags=["push"])

Endpoint = Annotated[str, StringConstraints(strip_whitespace=True, min_length=9, max_length=2048)]
Key = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
TEST_RATE = ratelimit.Rate(limit=5, period=600)


class PushConfigOut(Schema):
    available: bool  # the server can send Web Push (a VAPID key, the channel on)
    public_key: str | None  # the application server key browsers subscribe with
    subscriptions: int  # how many browsers this account has subscribed


class PushKeysIn(Schema):
    p256dh: Key
    auth: Key


class PushSubscriptionIn(Schema):
    """The browser's `PushSubscription.toJSON()`, without `expirationTime`."""

    endpoint: Endpoint
    keys: PushKeysIn


class PushEndpointIn(Schema):
    endpoint: Endpoint


class PushSubscriptionOut(Schema):
    id: int
    created: bool  # false: this browser was subscribed already (keys refreshed)


def _require(request) -> None:
    if not policy.can_manage_push_subscriptions(request.user):
        raise HttpError(403, "no access")


@router.get("/push/config", response=PushConfigOut, operation_id="getPushConfig")
def push_config(request):
    _require(request)
    return {
        "available": webpush.available(),
        "public_key": webpush.public_key() if webpush.available() else None,
        "subscriptions": PushSubscription.objects.filter(user_id=request.user.pk).count(),
    }


@router.post(
    "/push/subscriptions",
    response={200: PushSubscriptionOut, 201: PushSubscriptionOut},
    operation_id="subscribePush",
)
def subscribe(request, payload: PushSubscriptionIn):
    _require(request)
    if not webpush.available():
        raise HttpError(409, "notifications aren't set up on this server")
    if not webpush.endpoint_allowed(payload.endpoint):
        raise HttpError(422, "not a known push service")
    if not webpush.keys_valid(payload.keys.p256dh, payload.keys.auth):
        raise HttpError(422, "not a valid push subscription")
    user = request.user
    fields = {
        "p256dh": payload.keys.p256dh,
        "auth": payload.keys.auth,
        "user_agent": request.headers.get("User-Agent", "")[:255],
        "failures": 0,
    }
    # Endpoints are unique: if this account has it, no other account does.
    if PushSubscription.objects.filter(user_id=user.pk, endpoint=payload.endpoint).update(**fields):
        row = PushSubscription.objects.get(user_id=user.pk, endpoint=payload.endpoint)
        return Status(200, {"id": row.pk, "created": False})
    if PushSubscription.objects.filter(user_id=user.pk).count() >= settings.PUSH_MAX_PER_USER:
        raise HttpError(409, "too many devices with notifications; turn one off first")
    with connection.cursor() as cursor:
        cursor.execute("SELECT app.release_push_endpoint(%s)", [payload.endpoint])
    try:
        with transaction.atomic():
            row = PushSubscription.objects.create(user=user, endpoint=payload.endpoint, **fields)
    except IntegrityError as error:  # the same browser, twice at once
        raise HttpError(409, "this browser is being subscribed already") from error
    return Status(201, {"id": row.pk, "created": True})


@router.delete("/push/subscriptions", response={204: None}, operation_id="unsubscribePush")
def unsubscribe(request, payload: PushEndpointIn):
    _require(request)
    PushSubscription.objects.filter(user_id=request.user.pk, endpoint=payload.endpoint).delete()
    return Status(204, None)


@router.post("/push/test", response={202: None}, operation_id="sendTestPush")
def send_test(request):
    from .tasks import send_test_push

    _require(request)
    if not webpush.available():
        raise HttpError(409, "notifications aren't set up on this server")
    if not PushSubscription.objects.filter(user_id=request.user.pk).exists():
        raise HttpError(409, "no device has notifications on")
    ratelimit.enforce("push-test", str(request.user.pk), TEST_RATE)
    send_test_push.defer(user_id=request.user.pk)
    return Status(202, None)
