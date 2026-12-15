"""What the internet may reach (D-73, D-85; docs/tracking/exposure.md).

Until go-live (Authentik with 2FA, phase 8) only the two tracker ingestion endpoints are public.
This guard enforces that inside the app, so it never rests on a tunnel or dashboard rule alone:

- **Public host names** (`TRAVEL_PUBLIC_HOSTS`, e.g. the tunnel's hostname): with
  `TRAVEL_PUBLIC_SCOPE=tracker` (the default) every path except the ingest endpoints answers
  404. A server running with DEBUG answers 404 to every path on them, so pointing the tunnel at
  the development server by mistake exposes nothing.
- **Ingest-only servers** (`TRAVEL_INGEST_ONLY`, the `ingest` service the tunnel points at):
  the same allowlist whatever the Host header says (a tunnel "HTTP Host Header" override, for
  instance), plus `/healthz` for the container's own health check from inside the container.

- **Other public names** (`TRAVEL_PUBLIC_HOSTS` other than `TRAVEL_CANONICAL_HOST`, e.g.
  trips.example.org): every path except the ingest endpoints answers a permanent redirect to the
  same path on the canonical host (D-96). The target host comes from settings, never from the
  request, so it is not an open redirect. Ingest paths are served as on the canonical host, so a
  phone set up with the other name keeps working.
- **Requests through the tunnel** (`CF-Connecting-IP`) whose Host isn't a public name answer
  404 (a tunnel "HTTP Host Header" override would otherwise skip the scope rule; F-8).
- **Development servers** (DEBUG): any Host header Django would refuse answers a bare 404 too.
  Otherwise Django answers it with DEBUG's technical error page (status 400), which shows
  settings and a traceback, so a tunnel pointed at the dev server by mistake would leak them.

It runs right after SecurityMiddleware (so its 404s carry HSTS and the other security headers)
and before WhiteNoise, which would otherwise serve static files and the SPA bundle.

`HttpsRedirectMiddleware` sits between the two: with `DJANGO_SSL_REDIRECT` (production) plain
HTTP answers a permanent redirect to HTTPS, except the container's own `/healthz` and plain HTTP
on the server's loopback names (`is_local_http`), which is how the production app is reached
over an SSH port-forward before go-live (G-4, D-103). Requests through the tunnel always carry
the public host name, `X-Forwarded-Proto` and `CF-Connecting-IP`, so none of them is local.

`production_problems` lists why a production server must not start (auth.md §7.7, D-85 (3),
D-96); settings.py raises ImproperlyConfigured when it isn't empty.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from django.conf import settings
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseNotFound,
    HttpResponsePermanentRedirect,
)
from django.http.request import split_domain_port, validate_host

# Mirrors the two ingest routes in config/urls.py (a trailing slash is accepted there too);
# tests/test_exposure.py checks both agree.
INGEST_PATH = re.compile(r"/api/v1/ingest/(?:owntracks|overland)/?")
HEALTHZ = "/healthz"
LOOPBACK = frozenset({"127.0.0.1", "::1"})
SCOPES = ("tracker", "all")
# Host names (as request_domain returns them) that only reach the server from the server itself:
# the production web port is published on 127.0.0.1 only (D-28), and an SSH port-forward
# arrives there too. G-4's temporary redirect URI is http://localhost:8784/auth/callback.
LOCAL_NAMES = frozenset({"localhost", "127.0.0.1", "[::1]"})
# Cloudflare's tunnel adds both to every request it forwards (cloudflared passes them on).
TUNNEL_HEADERS = ("HTTP_X_FORWARDED_PROTO", "HTTP_CF_CONNECTING_IP")
TUNNEL_CLIENT_HEADER = "HTTP_CF_CONNECTING_IP"


def request_domain(request: HttpRequest) -> str:
    """The raw Host header's name, lower-case and without the port (Django ignores
    X-Forwarded-Host here too), read before ALLOWED_HOSTS is checked, so no decision here
    depends on that check running first. Empty if the header is missing or malformed."""
    domain, _port = split_domain_port(request.META.get("HTTP_HOST", "").lower())
    return domain


def is_public_host(request: HttpRequest) -> bool:
    domain = request_domain(request)
    return bool(domain) and domain in settings.TRAVEL_PUBLIC_HOSTS


def _debug_allows_host(domain: str) -> bool:
    """What Django's own host check accepts on a DEBUG server (the localhost names when
    ALLOWED_HOSTS is empty)."""
    allowed = settings.ALLOWED_HOSTS or [".localhost", "127.0.0.1", "[::1]"]
    return bool(domain) and validate_host(domain, allowed)


def through_tunnel(request: HttpRequest) -> bool:
    """The request came through the Cloudflare Tunnel: Cloudflare adds `CF-Connecting-IP` to
    every request it forwards (overwriting any the visitor sent), and nothing else on the
    server's loopback-only port sends it."""
    return TUNNEL_CLIENT_HEADER in request.META


def is_reachable(request: HttpRequest) -> bool:
    path = request.path_info
    if settings.DEBUG and not _debug_allows_host(request_domain(request)):
        return False
    if through_tunnel(request) and not is_public_host(request) and not settings.TRAVEL_INGEST_ONLY:
        # Through the tunnel the Host is always a public name, unless the route has an "HTTP
        # Host Header" override (docs/go-live.md forbids it). A loopback or other name would
        # skip the scope rule below, so setting the scope back to `tracker` (the first
        # rollback step) wouldn't close the app (F-8, D-107). The ingest-only service answers
        # only the tracker paths whatever the Host says, so it keeps accepting an override.
        return False
    if is_public_host(request):
        if settings.DEBUG:
            return False
        if settings.TRAVEL_PUBLIC_SCOPE != "all" or settings.TRAVEL_INGEST_ONLY:
            # Before go-live only the ingest paths; the other public names redirect first.
            return INGEST_PATH.fullmatch(path) is not None or (
                not settings.TRAVEL_INGEST_ONLY and canonical_redirect(request) is not None
            )
        return True
    if settings.TRAVEL_INGEST_ONLY:
        if INGEST_PATH.fullmatch(path):
            return True
        # The health check runs inside the container; nothing outside it connects from
        # loopback (published ports arrive from the Docker gateway address).
        return path == HEALTHZ and request.META.get("REMOTE_ADDR") in LOOPBACK
    return True


def canonical_redirect(request: HttpRequest) -> str | None:
    """Where a public name other than the canonical one sends this request: the same path and
    query on `https://<TRAVEL_CANONICAL_HOST>`. None for the canonical host itself, for hosts
    that aren't public, for the ingest paths and on ingest-only or DEBUG servers."""
    canonical = settings.TRAVEL_CANONICAL_HOST
    if (
        not canonical
        or settings.DEBUG
        or settings.TRAVEL_INGEST_ONLY
        or not is_public_host(request)
        or request_domain(request) == canonical
        or INGEST_PATH.fullmatch(request.path_info)
    ):
        return None
    # get_full_path() percent-encodes the path, so it can't end the URL's authority or add a
    # header line; the scheme and host are fixed above.
    return f"https://{canonical}{request.get_full_path()}"


def is_local_http(request: HttpRequest) -> bool:
    """Plain HTTP to one of the server's loopback names, not through the tunnel: the SSH
    port-forward to localhost (G-4) or the server itself. Only the HTTPS redirect is skipped for
    these; cookies stay Secure (Chrome and Firefox accept Secure cookies from
    http://localhost, Safari doesn't) and everything else is unchanged."""
    return (
        not request.is_secure()
        and request_domain(request) in LOCAL_NAMES
        and not is_public_host(request)
        and not any(header in request.META for header in TUNNEL_HEADERS)
    )


class HttpsRedirectMiddleware:
    """HTTPS only (auth.md §7.7): with `TRAVEL_SSL_REDIRECT` (DJANGO_SSL_REDIRECT), a plain-HTTP
    request answers a permanent redirect to the same URL over HTTPS, as Django's
    SECURE_SSL_REDIRECT would (same target, same refusal of hosts outside ALLOWED_HOSTS), except
    `/healthz` (the container's own health check) and `is_local_http` requests."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if (
            settings.TRAVEL_SSL_REDIRECT
            and not request.is_secure()
            and request.path_info != HEALTHZ
            and not is_local_http(request)
        ):
            return HttpResponsePermanentRedirect(
                f"https://{request.get_host()}{request.get_full_path()}"
            )
        return self.get_response(request)


def not_found() -> HttpResponse:
    response = HttpResponseNotFound(b"Not Found\n", content_type="text/plain; charset=utf-8")
    # This response skips the inner middleware (CSP, X-Frame-Options), so it sets its own.
    response["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    response["X-Frame-Options"] = "DENY"
    response["Cache-Control"] = "no-store"
    return response


class ExposureGuardMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if not is_reachable(request):
            return not_found()
        if target := canonical_redirect(request):
            response = HttpResponsePermanentRedirect(target)
            # Like not_found(): this response skips the inner middleware.
            response["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
            response["X-Frame-Options"] = "DENY"
            return response
        return self.get_response(request)


# The rate limiter trusts this header for client addresses (D-85 (4)); Cloudflare sets it.
CLIENT_IP_HEADER = "CF-Connecting-IP"
# Secret keys a production server must never run with (build step, tests, examples).
PLACEHOLDER_SECRET_KEYS = frozenset({"build-only", "test-only-not-secret", "generate"})
# Django's own deploy check (security.W009) asks for 50+ characters, 5+ of them different.
MIN_SECRET_KEY_LENGTH = 50
MIN_SECRET_KEY_UNIQUE = 5
REQUIRED_MIDDLEWARE = (
    "django.middleware.security.SecurityMiddleware",
    "travel.core.middleware.ApiNoStoreMiddleware",
    "travel.core.exposure.HttpsRedirectMiddleware",
    "travel.core.exposure.ExposureGuardMiddleware",
    "travel.core.bodylimit.BodySizeLimitMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
)
WHITENOISE = "whitenoise.middleware.WhiteNoiseMiddleware"
# These must wrap WhiteNoise's responses (the SPA's index.html, sw.js and assets), so they sit
# before it in MIDDLEWARE.
WRAP_WHITENOISE = (
    "travel.core.bodylimit.BodySizeLimitMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
)
# The largest default request body (F-2, D-107): the JSON API's biggest bodies (a drawn route
# of 10,000 points) stay well under 1 MiB; the tracker and upload-chunk endpoints have their
# own limits (travel.core.bodylimit).
MAX_DEFAULT_BODY_BYTES = 5 * 1024 * 1024
# How often a browser session must go back through the provider (F-3, D-108): at least once a
# day, and not so often that it is a redirect on every other click.
MIN_RECHECK_SECONDS = 60
MAX_RECHECK_SECONDS = 24 * 3600


def production_problems(conf: Mapping[str, Any]) -> list[str]:
    """Why a server facing the internet must not start: the production stack (TRAVEL_PRODUCTION)
    and its ingest-only service (TRAVEL_INGEST_ONLY). `conf` maps setting names to values
    (settings.py passes its own globals). The checklist is auth.md §7.7; HSTS is required on
    the ingest-only service and, for the rest, once the whole app is public (scope `all`)."""
    problems = []
    if conf["DEBUG"]:
        problems.append("DJANGO_DEBUG must be false")
    key = conf["SECRET_KEY"]
    if (
        len(key) < MIN_SECRET_KEY_LENGTH
        or len(set(key)) < MIN_SECRET_KEY_UNIQUE
        or key in PLACEHOLDER_SECRET_KEYS
        or key.startswith("django-insecure")
    ):
        problems.append(
            f"DJANGO_SECRET_KEY must be a generated secret of {MIN_SECRET_KEY_LENGTH}+ characters"
        )
    if conf["SECURE_PROXY_SSL_HEADER"] is None:
        problems.append("DJANGO_BEHIND_TLS_PROXY must be true (the tunnel terminates TLS)")
    if not conf["TRAVEL_SSL_REDIRECT"]:
        problems.append("DJANGO_SSL_REDIRECT must be true (HTTPS only)")
    hsts_required = conf["TRAVEL_INGEST_ONLY"] or conf["TRAVEL_PUBLIC_SCOPE"] == "all"
    if hsts_required and conf["SECURE_HSTS_SECONDS"] <= 0:
        problems.append("DJANGO_HSTS_SECONDS must be positive")
    if not (conf["SESSION_COOKIE_SECURE"] and conf["CSRF_COOKIE_SECURE"]):
        problems.append("DJANGO_SECURE_COOKIES must be true")
    if not conf["TRAVEL_PUBLIC_HOSTS"]:
        problems.append("TRAVEL_PUBLIC_HOSTS must name the public host name")
    if LOCAL_NAMES & {_bracketed(host) for host in conf["TRAVEL_PUBLIC_HOSTS"]}:
        problems.append("TRAVEL_PUBLIC_HOSTS must not name localhost or a loopback address")
    allowed = conf["ALLOWED_HOSTS"]
    if "*" in allowed or any(host.startswith(".") for host in allowed):
        problems.append("DJANGO_ALLOWED_HOSTS must not contain '*' or '.domain' wildcards")
    if (conf["RATELIMIT_CLIENT_IP_HEADER"] or "").lower() != CLIENT_IP_HEADER.lower():
        problems.append(f"RATELIMIT_CLIENT_IP_HEADER must be {CLIENT_IP_HEADER}")
    if not conf["SECURE_CONTENT_TYPE_NOSNIFF"]:
        problems.append("SECURE_CONTENT_TYPE_NOSNIFF must be true")
    if conf["SECURE_REFERRER_POLICY"] != "same-origin":
        problems.append("SECURE_REFERRER_POLICY must be same-origin")
    if conf["X_FRAME_OPTIONS"] != "DENY":
        problems.append("X_FRAME_OPTIONS must be DENY")
    csp = conf["SECURE_CSP"] or {}
    if not csp.get("default-src") or csp.get("frame-ancestors") != ["'none'"]:
        problems.append("SECURE_CSP must set default-src and frame-ancestors 'none'")
    middleware = list(conf["MIDDLEWARE"])
    missing = [name for name in REQUIRED_MIDDLEWARE if name not in middleware]
    if missing:
        problems.append("MIDDLEWARE must include " + ", ".join(missing))
    elif WHITENOISE in middleware and any(
        middleware.index(name) > middleware.index(WHITENOISE) for name in WRAP_WHITENOISE
    ):
        # WhiteNoise answers without calling the middleware after it (F-1, D-107).
        problems.append(
            "MIDDLEWARE must put the CSP, X-Frame-Options and body-size middleware before "
            "WhiteNoiseMiddleware"
        )
    body_limit = conf["DATA_UPLOAD_MAX_MEMORY_SIZE"]
    if body_limit is None or conf["TRAVEL_UPLOAD_MAX_BYTES"] <= 0:
        problems.append("upload size limits must be set")
    elif body_limit > MAX_DEFAULT_BODY_BYTES:
        problems.append(
            f"DATA_UPLOAD_MAX_MEMORY_SIZE must be at most {MAX_DEFAULT_BODY_BYTES} bytes "
            "(larger bodies only on the endpoints with their own limits)"
        )
    if conf["OIDC_BACKCHANNEL_URL"]:
        problems.append("OIDC_BACKCHANNEL_URL is for development only (D-57)")
    issuer = conf["OIDC_ISSUER"]
    if issuer and not issuer.startswith("https://"):
        problems.append("OIDC_ISSUER must be an https:// address (no mock provider)")
    extra = [i for i in conf.get("OIDC_ACCEPTED_ISSUERS", []) if i != issuer]
    if any(not i.startswith("https://") for i in extra):
        problems.append("OIDC_EXTRA_ISSUERS must be https:// addresses (no mock provider)")
    signs_in = not conf["TRAVEL_INGEST_ONLY"]  # compose.prod.yaml blanks `ingest`'s secret
    if signs_in and not issuer and conf["TRAVEL_PUBLIC_SCOPE"] == "all":
        # Without an issuer the claims checks skip the issuer comparison (F-9, D-107).
        problems.append(
            "OIDC_ISSUER, OIDC_CLIENT_ID and OIDC_CLIENT_SECRET must be set once "
            "TRAVEL_PUBLIC_SCOPE=all (the sign-in provider)"
        )
    if issuer and signs_in:
        if not (conf["OIDC_CLIENT_ID"] and conf["OIDC_CLIENT_SECRET"]):
            problems.append(
                "OIDC_CLIENT_ID and OIDC_CLIENT_SECRET must be set (a confidential client)"
            )
    recheck = conf["OIDC_SESSION_RECHECK_SECONDS"]
    if signs_in and not MIN_RECHECK_SECONDS <= recheck <= MAX_RECHECK_SECONDS:
        problems.append(
            f"OIDC_SESSION_RECHECK_SECONDS must be {MIN_RECHECK_SECONDS}..{MAX_RECHECK_SECONDS} "
            "(sessions re-checked with the provider, F-3)"
        )
    if signs_in and conf.get("IDENTITY_PROVISIONER", "manual") != "manual":
        # The stub only records approvals (development); nobody would ever get an account.
        problems.append("IDENTITY_PROVISIONER must be manual (the stub is for development)")
    problems.extend(request_access_problems(conf))
    if not conf["OIDC_REQUIRED_GROUP"]:
        problems.append("OIDC_REQUIRED_GROUP must name the app's group (travel-users)")
    if not conf["OIDC_SECOND_FACTOR_AMR"]:
        problems.append("OIDC_SECOND_FACTOR_AMR must list the second-factor methods (G-5)")
    if not valhalla_url_is_private(conf.get("VALHALLA_URL", "")):
        problems.append(
            f"VALHALLA_URL must be http(s):// the compose service ({VALHALLA_SERVICE}) or a "
            "private address: map matching sends it raw location points (rule 13)"
        )
    return problems


# The shared routing engine's compose service (valhalla/compose.yaml), reached over the
# `valhalla` network.
VALHALLA_SERVICE = "valhalla"


def valhalla_url_is_private(url: str) -> bool:
    """VALHALLA_URL names the compose service or a private (or loopback) IP address, without
    credentials (delta review M-7, D-410). Any other host name could resolve to a hosted
    service, which raw points must never reach."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        parts.port  # noqa: B018 - raises ValueError for a malformed port
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or parts.username or parts.password or not host:
        return False
    if host == VALHALLA_SERVICE:
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return (address.is_private or address.is_loopback) and not address.is_global


# Cloudflare's documented Turnstile test secrets (always pass, always fail, token already spent):
# a server facing the internet must never accept them (travel.accounts.turnstile).
TURNSTILE_TEST_SECRETS = frozenset(
    {
        "1x0000000000000000000000000000000AA",
        "2x0000000000000000000000000000000AA",
        "3x0000000000000000000000000000000AA",
    }
)


def request_access_problems(conf: Mapping[str, Any]) -> list[str]:
    """The public request-access form (auth.md §7.3) is off in production by default. Turned on,
    it needs real Turnstile keys, an SMTP server to tell the Admin and the person, and the public
    origin for the emails' links."""
    if not conf.get("TRAVEL_REQUEST_ACCESS") or conf["TRAVEL_INGEST_ONLY"]:
        return []
    problems = []
    secret = conf.get("TURNSTILE_SECRET_KEY") or ""
    if not secret or secret in TURNSTILE_TEST_SECRETS or not conf.get("TURNSTILE_SITE_KEY"):
        problems.append(
            "TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY must be Cloudflare's keys for this site "
            "(not the test keys) while TRAVEL_REQUEST_ACCESS is on"
        )
    if not conf.get("SMTP_HOST"):
        problems.append("SMTP_HOST must be set while TRAVEL_REQUEST_ACCESS is on")
    if not (conf.get("TRAVEL_PUBLIC_BASE_URL") or "").startswith("https://"):
        problems.append("TRAVEL_PUBLIC_BASE_URL must be the https:// origin for emails' links")
    return problems


def _bracketed(host: str) -> str:
    """A host as request_domain spells it: IPv6 addresses in brackets."""
    return f"[{host}]" if ":" in host and not host.startswith("[") else host
