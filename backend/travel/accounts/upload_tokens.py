"""The companion app's upload tokens (work-order item 32b, D-290): `upl_` + 32 random bytes in
base64url, item 7's device-token pattern (travel/tracking/tokens.py).

The token exists in clear only in the response that creates it and in the companion's
`Authorization: Bearer` header. The database stores its SHA-256 (checked:
`uploadtoken_hash_is_sha256`), the rate limiter an HMAC of that hash, and nothing logs it:
`travel.core.api_auth.UploadTokenAuth` keeps only the hash, functions that hold it are marked
`sensitive_variables`, Django's error reports hide the Authorization header, and every log line
passes through the redacting formatter (travel/core/logredact.py).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import secrets
from dataclasses import dataclass

from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from travel.core import policy
from travel.core.rls import set_context

from .models import UploadToken, User

PREFIX = "upl_"
RANDOM_BYTES = 32
TOKEN_PATTERN = re.compile(r"upl_[A-Za-z0-9_-]{43}")
DISPLAY_LENGTH = 8  # "upl_" plus 4 random characters
# Writing the last use on every chunk would be a write per request for nothing.
TOUCH_EVERY = dt.timedelta(minutes=1)


class Refused(Exception):
    """Unknown, revoked, or an owner who may no longer upload. The companion gets the same 401
    for each."""


@dataclass(frozen=True, repr=False)
class NewToken:
    secret: str
    token_hash: str
    display_prefix: str


def hash_token(secret: str) -> str:
    return hashlib.sha256(secret.encode("ascii")).hexdigest()


@sensitive_variables()
def generate() -> NewToken:
    secret = PREFIX + secrets.token_urlsafe(RANDOM_BYTES)
    return NewToken(
        secret=secret, token_hash=hash_token(secret), display_prefix=secret[:DISPLAY_LENGTH]
    )


@sensitive_variables()
def well_formed_hash(candidate: str) -> str | None:
    """The token's hash, or None when it isn't an upload token at all."""
    if TOKEN_PATTERN.fullmatch(candidate) is None:
        return None
    return hash_token(candidate)


def resolve(token_hash: str) -> tuple[User, UploadToken]:
    """The live token for this hash and its owner, with the request now acting as the token
    (its own row-level-security context: its uploads only). Runs in the request's transaction."""
    set_context(None, "upload")
    row = (
        UploadToken.objects.filter(token_hash=token_hash)
        .values("id", "user_id", "revoked_at")
        .first()
    )
    set_context(None)
    if row is None or row["revoked_at"] is not None:
        raise Refused
    set_context(row["user_id"], upload_token=row["id"])
    # Both reads go through the token context's policies: an inactive account, or a token
    # revoked since the lookup, sees neither.
    user = User.objects.filter(pk=row["user_id"]).first()
    token = UploadToken.objects.filter(pk=row["id"]).first()
    if user is None or token is None or not policy.can_use_upload_token(user, token):
        set_context(None)
        raise Refused
    now = timezone.now()
    if token.last_used_at is None or now - token.last_used_at >= TOUCH_EVERY:
        UploadToken.objects.filter(pk=token.pk).update(last_used_at=now)
        token.last_used_at = now
    return user, token
