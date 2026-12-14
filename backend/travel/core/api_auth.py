"""Authentication for the JSON API: Django session (browser, CSRF-checked), an OIDC bearer
access token (Android companion, once it signs in through Authentik), or the companion's upload
token (D-290; the photo-upload endpoints, and the import uploads with its `imports` scope,
D-430). Either way the request's RLS context ends up as the user, for an upload token in the
token's own narrower context."""

import requests
from django.conf import settings
from django.views.decorators.debug import sensitive_variables
from ninja.errors import HttpError
from ninja.security import HttpBearer, SessionAuth

from travel.accounts import oidc, provisioning, upload_tokens
from travel.accounts.models import UploadToken, User
from travel.core import policy, ratelimit
from travel.core.ratelimit import Rate
from travel.core.rls import set_context

WINDOW_SECONDS = 60
UPLOAD_TOKEN_REFUSED = "a valid upload token is required"  # noqa: S105 (a message)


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


API_PATH = "/api/"


class UploadTokenScrubMiddleware:
    """Take the companion's upload token out of API requests before anything can record it
    (item 7's pattern, tracking/middleware.py): an `Authorization: Bearer upl_…` header leaves
    `META` and only its SHA-256 stays, as `request.upload_token_hash` ("" for a malformed one;
    None when the request has none). Every route, not only the upload endpoints: a token sent
    anywhere else is refused, and its refusal is logged with the request attached."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.upload_token_hash = None
        if request.path_info.startswith(API_PATH):
            take_token(request)
        return self.get_response(request)


@sensitive_variables()
def take_token(request) -> None:
    header = request.META.get("HTTP_AUTHORIZATION", "")
    scheme, _, value = header.strip().partition(" ")
    value = value.strip()
    if scheme.lower() != "bearer" or not value.startswith(upload_tokens.PREFIX):
        return
    del request.META["HTTP_AUTHORIZATION"]
    request.__dict__.pop("headers", None)  # HttpRequest.headers: a cached copy of META
    request.upload_token_hash = upload_tokens.well_formed_hash(value) or ""


class UploadTokenAuth(HttpBearer):
    """The companion's upload token (D-290), accepted on the photo-upload endpoints only. It
    reads the hash `UploadTokenScrubMiddleware` left; the token itself is gone by then.

    A request that presents one is judged by it alone: a refused token answers 401 here rather
    than falling through to the other classes. Limits before the lookup: per address, then per
    token (by its hash).

    `scope`: the endpoints also need the token to have that scope (403 without; item 44c,
    D-430): the import uploads take `imports`."""

    def __init__(self, scope: str | None = None):
        super().__init__()
        self.scope = scope

    def __call__(self, request):
        token_hash = getattr(request, "upload_token_hash", None)
        if token_hash is None:
            return None
        ratelimit.enforce(
            "upload-ip",
            ratelimit.client_ip(request),
            Rate(limit=settings.UPLOAD_TOKEN_RATE_PER_IP, period=WINDOW_SECONDS),
        )
        if not token_hash:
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
        if self.scope is not None and not policy.token_has_scope(device, self.scope):
            raise HttpError(403, f"this device's pairing can't do that (no {self.scope} scope)")
        request.user = user
        request.upload_token = device
        return user

    def authenticate(self, _request, _token):  # pragma: no cover (__call__ never asks)
        return None


API_AUTH = [BrowserSession(), OidcBearer()]
# The photo-upload endpoints: also the companion's upload token.
UPLOAD_AUTH = [BrowserSession(), UploadTokenAuth(), OidcBearer()]
# The import-upload endpoints (item 44c, D-430): also a token given the `imports` scope at
# pairing; a token without it gets 403.
IMPORT_AUTH = [BrowserSession(), UploadTokenAuth(scope=UploadToken.Scope.IMPORTS), OidcBearer()]
