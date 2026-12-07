"""Authentication for the JSON API: Django session (browser, CSRF-checked), an OIDC bearer
access token (Android companion, once it signs in through Authentik), or the companion's upload
token (D-290; the photo-upload endpoints only). Either way the request's RLS context ends up as
the user, for an upload token in the token's own narrower context."""

import requests
from django.conf import settings
from django.views.decorators.debug import sensitive_variables
from ninja.errors import HttpError
from ninja.security import HttpBearer, SessionAuth

from travel.accounts import oidc, provisioning, upload_tokens
from travel.accounts.models import User
from travel.core import ratelimit
from travel.core.ratelimit import Rate
from travel.core.rls import set_context

WINDOW_SECONDS = 60
UPLOAD_TOKEN_REFUSED = "a valid upload token is required"


class BrowserSession(SessionAuth):
    """Session cookie; Django Ninja checks CSRF for unsafe methods.

    Only when there is a session cookie: CSRF protects what the cookie authenticates, and
    without one this class can't authenticate anyone. Checking anyway would refuse every
    bearer client's write (it has no CSRF cookie) before the bearer classes are asked."""

    def _get_key(self, request):
        if self.param_name not in request.COOKIES:
            return None
        return super()._get_key(request)


class OidcBearer(HttpBearer):
    def authenticate(self, request, token: str):
        if token.startswith(upload_tokens.PREFIX):
            return None  # the companion's upload token, never a provider's
        try:
            claims = oidc.validate_access_token(token)
        except (oidc.InvalidToken, requests.RequestException):
            # An unreachable provider is no user, not a 500 (F-7).
            return None
        # Each request re-checks what the token says (F-3, D-108): a token minted after the
        # account left `travel-users`, or after a password-only sign-in, is refused. A refreshed
        # access token carries the provider's current groups.
        if not (
            provisioning.has_required_group(claims) and provisioning.shows_second_factor(claims)
        ):
            return None
        set_context(None, ctx="auth")
        user = User.objects.filter(
            oidc_issuer=claims["iss"], oidc_sub=claims["sub"], is_active=True
        ).first()
        if user is None:
            # Accounts are created at the first web login (PLAN.md D-55).
            set_context(None)
            return None
        set_context(user.pk)
        request.user = user
        request.via_bearer = True  # the Android companion (e.g. raw files record their origin)
        return user


class UploadTokenAuth(HttpBearer):
    """The companion's upload token (D-290), accepted on the photo-upload endpoints only.

    A request that presents one is judged by it alone: a refused token answers 401 here rather
    than falling through to the other classes. Limits before the lookup: per address, then per
    token (by its hash). The token itself goes no further than this method."""

    @sensitive_variables()
    def authenticate(self, request, token: str):
        if not token.startswith(upload_tokens.PREFIX):
            return None
        token_hash = upload_tokens.well_formed_hash(token)
        del token
        ratelimit.enforce(
            "upload-ip",
            ratelimit.client_ip(request),
            Rate(limit=settings.UPLOAD_TOKEN_RATE_PER_IP, period=WINDOW_SECONDS),
        )
        if token_hash is None:
            raise HttpError(401, UPLOAD_TOKEN_REFUSED)
        ratelimit.enforce(
            "upload-token",
            token_hash,
            Rate(limit=settings.UPLOAD_TOKEN_RATE_PER_TOKEN, period=WINDOW_SECONDS),
        )
        try:
            user, device = upload_tokens.resolve(token_hash)
        except upload_tokens.Refused:
            raise HttpError(401, UPLOAD_TOKEN_REFUSED) from None
        request.user = user
        request.upload_token = device
        return user


API_AUTH = [BrowserSession(), OidcBearer()]
# The photo-upload endpoints: also the companion's upload token.
UPLOAD_AUTH = [BrowserSession(), UploadTokenAuth(), OidcBearer()]
