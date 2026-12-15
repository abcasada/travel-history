"""Django settings. Everything environment-specific comes from environment variables
(see .env.example at the repo root); there are no per-environment settings modules."""

import re
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from environs import Env

env = Env()

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = env.str("DJANGO_SECRET_KEY")
DEBUG = env.bool("DJANGO_DEBUG", False)

# --- Internet exposure (D-73, D-85; docs/tracking/exposure.md) ------------------------------
# Host names the internet reaches this app by (the Cloudflare Tunnel's hostname). They are
# always allowed hosts and trusted HTTPS origins, and always guarded (travel/core/exposure.py):
# with TRAVEL_PUBLIC_SCOPE=tracker (until go-live) they reach only the tracker endpoints, "all"
# opens the whole app (go-live, after Authentik with 2FA), and a DEBUG server answers nothing.
TRAVEL_PUBLIC_HOSTS = [  # type: ignore[var-annotated]  # env.list is untyped
    host for raw in env.list("TRAVEL_PUBLIC_HOSTS", []) if (host := raw.strip().lower().rstrip("."))
]
TRAVEL_PUBLIC_SCOPE = env.str("TRAVEL_PUBLIC_SCOPE", "tracker")
# The public name the app lives at; the other public names answer a permanent redirect to the
# same path on it, except the tracker endpoints (D-96). Default: the first public host.
TRAVEL_CANONICAL_HOST = env.str("TRAVEL_CANONICAL_HOST", "").strip().lower().rstrip(".") or next(
    iter(TRAVEL_PUBLIC_HOSTS), ""
)
# The internet-facing `ingest` service: the tracker endpoints only, whatever the Host header.
TRAVEL_INGEST_ONLY = env.bool("TRAVEL_INGEST_ONLY", False)
# The production stack (compose.prod.yaml, D-96): refuses to start without the production
# settings of auth.md §7.7 (checked at the end of this file).
TRAVEL_PRODUCTION = env.bool("TRAVEL_PRODUCTION", False)

ALLOWED_HOSTS = [
    *env.list("DJANGO_ALLOWED_HOSTS", ["localhost", "127.0.0.1"]),
    *TRAVEL_PUBLIC_HOSTS,
]
CSRF_TRUSTED_ORIGINS = [
    *env.list("DJANGO_CSRF_TRUSTED_ORIGINS", []),
    *(f"https://{host}" for host in TRAVEL_PUBLIC_HOSTS),
]

# GeoDjango finds these with ctypes; pin them so a base-image change fails loudly.
GDAL_LIBRARY_PATH = env.str("GDAL_LIBRARY_PATH", None)
GEOS_LIBRARY_PATH = env.str("GEOS_LIBRARY_PATH", None)

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "django.contrib.gis",
    "django.contrib.postgres",
    "procrastinate.contrib.django",
    "travel.core",
    "travel.accounts",
    "travel.geo",
    "travel.trips",
    "travel.vehicles",
    "travel.history",
    "travel.flights",
    "travel.media",
    "travel.public",
    "travel.tracking",
    "travel.routing",
    "travel.stats",
]

MIDDLEWARE = [
    # First: takes a tracker's `?token=` out of the URL before anything can log or echo it.
    "travel.tracking.middleware.IngestTokenScrubMiddleware",
    # The same for the companion's upload tokens on the JSON API (D-290).
    "travel.core.api_auth.UploadTokenScrubMiddleware",
    "django.middleware.security.SecurityMiddleware",
    # API answers aren't stored by any cache unless the endpoint says otherwise (M-8, D-410).
    "travel.core.middleware.ApiNoStoreMiddleware",
    # HTTPS only (DJANGO_SSL_REDIRECT), except plain HTTP on localhost: the SSH port-forward
    # (G-4). Replaces Django's SECURE_SSL_REDIRECT, which can't exempt by host.
    "travel.core.exposure.HttpsRedirectMiddleware",
    # Before WhiteNoise: public host names reach only the tracker endpoints until go-live.
    "travel.core.exposure.ExposureGuardMiddleware",
    # Before WhiteNoise too, so they wrap the files it serves: the installed PWA's index.html
    # (which the service worker precaches and answers every navigation with), sw.js and the
    # assets carry the CSP and X-Frame-Options like every page (F-1, D-107).
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Per-endpoint body limits before anything reads a body (F-2, D-107).
    "travel.core.bodylimit.BodySizeLimitMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    # Public pages (/t/, /u/, /pm/) never see or set a cookie: their requests lose them here,
    # before the session and CSRF middleware (travel.public, D-420).
    "travel.public.middleware.PublicPagesMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    # Sets request.user and the row-level-security context in one transaction per request
    # (replaces django.contrib.auth.middleware.AuthenticationMiddleware).
    "travel.core.middleware.RlsContextMiddleware",
    "travel.core.loginwall.LoginWallMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
            ],
        },
    },
]


def _db(user_var: str, password_var: str, default_user: str) -> dict:
    return {
        "ENGINE": "django.contrib.gis.db.backends.postgis",
        "HOST": env.str("DB_HOST", "db"),
        "PORT": env.int("DB_PORT", 5432),
        "NAME": env.str("DB_NAME", "travel"),
        "USER": env.str(user_var, default_user),
        "PASSWORD": env.str(password_var, ""),
        "CONN_MAX_AGE": env.int("DB_CONN_MAX_AGE", 60),
        "CONN_HEALTH_CHECKS": True,
    }


# `default` is the runtime role (travel_app, subject to row-level security). Migrations run in a
# separate one-shot container whose DB_USER is travel_owner. `public` is the read-only role the
# public renderer uses; it can only read the public snapshot tables (PLAN.md §6.5).
DATABASES = {
    "default": _db("DB_USER", "DB_PASSWORD", "travel_app"),
    # The rate limiter's own autocommit connection, same role (D-77): counts are final at once,
    # whatever happens to the request's transaction, and bucket row locks last one statement.
    "ratelimit": {
        **_db("DB_USER", "DB_PASSWORD", "travel_app"),
        "TEST": {"MIRROR": "default"},
    },
    "public": {
        **_db("DB_PUBLIC_USER", "DB_PUBLIC_PASSWORD", "travel_public"),
        "TEST": {"MIRROR": "default"},
    },
}
DATABASE_ROUTERS: list[str] = []
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.ModelBackend"]
LOGIN_URL = "/auth/login"

# Header with the real client address when every request arrives through a proxy (e.g.
# "CF-Connecting-IP" behind the Cloudflare Tunnel); empty = use the socket address.
RATELIMIT_CLIENT_IP_HEADER = env.str("RATELIMIT_CLIENT_IP_HEADER", "")

# --- Routing (docs/design/routing.md §13) ---------------------------------------------------
# The self-hosted Valhalla (separate compose project, shared `valhalla` network) and the polygon
# where it has data (travel/routing/coverage/<name>.geojson, or a path to a .geojson file).
VALHALLA_URL = env.str("VALHALLA_URL", "http://valhalla:8002")
VALHALLA_COVERAGE = env.str("VALHALLA_COVERAGE", "kansas")
# Build date of the OSM extract behind the tiles (YYYY-MM-DD; BUILD_INFO.json's
# extract_last_modified). Empty = the tile build time from Valhalla's /status.
VALHALLA_DATA_DATE = env.str("VALHALLA_DATA_DATE", "")
# Hosted fallback outside coverage (routing.md §13.1, Q-9): skipped cleanly while the key is empty.
ORS_API_KEY = env.str("ORS_API_KEY", "")
ORS_URL = env.str("ORS_URL", "https://api.openrouteservice.org")
# Emergency fallback: at most 1 request/s globally, identifying User-Agent, no personal data.
FOSSGIS_OSRM_URL = env.str("FOSSGIS_OSRM_URL", "https://routing.openstreetmap.de/routed-car")
ROUTING_FOSSGIS_ENABLED = env.bool("ROUTING_FOSSGIS_ENABLED", True)
ROUTING_USER_AGENT = env.str(
    "ROUTING_USER_AGENT", "travel-history/1 (+https://travel.adamcasada.com)"
)
ROUTING_TIMEOUT = env.float("ROUTING_TIMEOUT", 15.0)  # seconds per provider request
# Valhalla may run on another machine on the LAN (the desktop, D-520): connecting to it gives up
# after this many seconds, and after a failed connection routes skip it for VALHALLA_RETRY_SECONDS.
VALHALLA_CONNECT_TIMEOUT = env.float("VALHALLA_CONNECT_TIMEOUT", 3.0)
VALHALLA_RETRY_SECONDS = env.float("VALHALLA_RETRY_SECONDS", 60.0)
ROUTING_CACHE_SECONDS = env.int("ROUTING_CACHE_SECONDS", 600)  # identical requests (§13.1)
# Map matching of drive legs (§13.3): seconds per Valhalla trace_route request (a 16,000-point
# chunk takes longer than a route).
MAP_MATCH_TIMEOUT = env.float("MAP_MATCH_TIMEOUT", 120.0)

# --- Tracker ingestion (PLAN.md §9.1) -------------------------------------------------------
# Public origin trackers post to (e.g. https://travel.example.org, item 8); empty = the address
# the browser used when the token was created.
TRACKER_BASE_URL = env.str("TRACKER_BASE_URL", "")
TRACKER_MAX_BODY_BYTES = env.int("TRACKER_MAX_BODY_BYTES", 5 * 1024 * 1024)
TRACKER_MAX_POINTS = env.int("TRACKER_MAX_POINTS", 1000)  # per request (Overland batches)
TRACKER_RATE_PER_TOKEN = env.int("TRACKER_RATE_PER_TOKEN", 120)  # requests per minute
TRACKER_RATE_PER_IP = env.int("TRACKER_RATE_PER_IP", 600)  # requests per minute, all tokens
TRACKER_MAX_SPEED_MPS = env.float("TRACKER_MAX_SPEED_MPS", 400.0)  # plausibility flag limit
TRACKER_MAX_TOKENS_PER_USER = env.int("TRACKER_MAX_TOKENS_PER_USER", 20)  # active tokens

# --- OIDC (PLAN.md §7.1, §7.2) -------------------------------------------------------------
OIDC_ISSUER = env.str("OIDC_ISSUER", "")
OIDC_CLIENT_ID = env.str("OIDC_CLIENT_ID", "")
OIDC_CLIENT_SECRET = env.str("OIDC_CLIENT_SECRET", "")
# Development only: internal base URL for server-to-server calls to the provider (see oidc.py).
OIDC_BACKCHANNEL_URL = env.str("OIDC_BACKCHANNEL_URL", "")
# Only members of this provider group may use the app ("" disables the check; production
# refuses that).
OIDC_REQUIRED_GROUP = env.str("OIDC_REQUIRED_GROUP", "travel-users")
# G-5 (D-103): when an ID token lists its authentication methods (`amr`), one must be one of
# these. Authentik: "mfa" = password plus an authenticator, "user" = a passkey; ["pwd"] alone
# is refused. Tokens without `amr` pass ("" disables the check; production refuses that).
OIDC_SECOND_FACTOR_AMR = env.list("OIDC_SECOND_FACTOR_AMR", ["mfa", "user"])
# Bearer tokens: Authentik issues one issuer per provider (web + Android).
OIDC_ACCEPTED_ISSUERS = [i for i in [OIDC_ISSUER, *env.list("OIDC_EXTRA_ISSUERS", [])] if i]
OIDC_ACCEPTED_AUDIENCES = [a for a in [OIDC_CLIENT_ID, *env.list("OIDC_EXTRA_AUDIENCES", [])] if a]
# Approvals and destructive admin actions need a login at most this many seconds old.
REAUTH_MAX_AGE = env.int("REAUTH_MAX_AGE", 300)
# F-3 (D-108): a browser session goes back through the provider this long after the provider
# last vouched for it (sign-in), so an account removed from the group, or a user deactivated in
# Authentik, loses access at its next request after that. While the provider's own session
# lives, the trip there needs no typing. 0 = off (development and tests); production forces
# 3600 (compose.prod.yaml) and refuses anything outside 60..86400.
OIDC_SESSION_RECHECK_SECONDS = env.int("OIDC_SESSION_RECHECK_SECONDS", 0)
# Per-address limits on the public pages (auth.md §7.7): sign-in starts and provider callbacks
# per 10 minutes each, landing-page views per minute.
AUTH_RATE_PER_IP = env.int("AUTH_RATE_PER_IP", 30)
LANDING_RATE_PER_IP = env.int("LANDING_RATE_PER_IP", 60)

# --- Request access (auth.md §7.3, work-order item 36) -------------------------------------
# The public form at /request-access and the landing page's "Request access" button. On in
# development and lanes; off in production until Adam turns it on (docs/go-live.md "Request
# access": Turnstile keys, the email provider and its DNS records first). Off, the form answers
# 404 and the landing page offers only Sign in.
# compose passes an empty value for "unset", which means the default here.
TRAVEL_REQUEST_ACCESS = (
    env.bool("TRAVEL_REQUEST_ACCESS")
    if env.str("TRAVEL_REQUEST_ACCESS", "")
    else not TRAVEL_PRODUCTION
)
# Cloudflare Turnstile. The defaults are Cloudflare's documented always-pass test keys: they are
# checked without a network call, and production refuses them (travel.accounts.turnstile).
TURNSTILE_SITE_KEY = env.str("TURNSTILE_SITE_KEY", "1x00000000000000000000AA")
TURNSTILE_SECRET_KEY = env.str("TURNSTILE_SECRET_KEY", "1x0000000000000000000000000000000AA")
TURNSTILE_TIMEOUT = env.float("TURNSTILE_TIMEOUT", 10.0)
# Form posts per address an hour, and requests per email address a day (the limiter keys an
# HMAC of the address, never the address; D-77). Over the email limit the answer is the same
# thanks, and nothing is stored.
REQUEST_ACCESS_POSTS_PER_IP = env.int("REQUEST_ACCESS_POSTS_PER_IP", 5)
REQUEST_ACCESS_PER_EMAIL = env.int("REQUEST_ACCESS_PER_EMAIL", 3)
# The form's largest body: a few short fields and the Turnstile token (F-2's per-endpoint rule).
REQUEST_ACCESS_MAX_BODY_BYTES = env.int("REQUEST_ACCESS_MAX_BODY_BYTES", 16 * 1024)
# Every answer to a form post takes at least this long, so the time taken doesn't tell which
# branch ran (stored, allowlisted, over the email limit, the honeypot). 0 in tests.
REQUEST_ACCESS_MIN_SECONDS = env.float("REQUEST_ACCESS_MIN_SECONDS", 0.5)
# Who turns an approved request into an identity at the provider (travel.accounts.provisioning):
# "stub" records the call (development and tests), "manual" leaves it to the Admin in Authentik
# (production's default; production refuses "stub"). An Authentik API provisioner is a later
# item: it needs an API token (auth.md §7.2 step 6).
IDENTITY_PROVISIONER = env.str("IDENTITY_PROVISIONER", "") or (
    "manual" if TRAVEL_PRODUCTION else "stub"
)
# The origin in emails' links (the approval page, sign-in). Never taken from a request's Host.
TRAVEL_PUBLIC_BASE_URL = env.str("TRAVEL_PUBLIC_BASE_URL", "").rstrip("/")
# Web Push (auth.md §7.5, item 37, travel.accounts.webpush). The VAPID private key: a P-256
# key as base64url (`./dev vapid-keys` writes one into .env; production's goes in .env.prod,
# docs/go-live.md). The public key is derived from it. Empty: no Web Push.
VAPID_PRIVATE_KEY = env.str("VAPID_PRIVATE_KEY", "")
# The contact the push services see in each request's VAPID token: this site's own address,
# never a person's (rule 13). Apple refuses anything but https or mailto.
VAPID_SUBJECT = env.str("VAPID_SUBJECT", "") or (
    TRAVEL_PUBLIC_BASE_URL
    if TRAVEL_PUBLIC_BASE_URL.startswith("https://")
    else "mailto:noreply@example.com"
)
# Push services a subscription may point at (host names; a leading dot allows subdomains): the
# worker posts to the endpoint, so anything else (an internal address) is refused.
PUSH_SERVICE_HOSTS = env.list(
    "PUSH_SERVICE_HOSTS",
    [
        "fcm.googleapis.com",  # Chrome, Edge on Android, Samsung Internet
        ".push.services.mozilla.com",  # Firefox
        ".push.apple.com",  # Safari, iOS home-screen apps
        ".notify.windows.com",  # Edge on Windows
    ],
)
PUSH_TIMEOUT = env.float("PUSH_TIMEOUT", 10.0)
# How long a push service keeps an undelivered notification (a phone switched off).
PUSH_TTL_SECONDS = env.int("PUSH_TTL_SECONDS", 86_400)
PUSH_MAX_PER_USER = env.int("PUSH_MAX_PER_USER", 10)
# How people hear about things (auth.md §7.5, travel.accounts.notify). Empty means the default:
# email, plus Web Push once a VAPID key exists (production stays email-only until Adam adds one).
NOTIFY_CHANNELS = [c.strip() for c in env.str("NOTIFY_CHANNELS", "").split(",") if c.strip()] or (
    ["email", "webpush"] if VAPID_PRIVATE_KEY else ["email"]
)
# Personal invite links (auth.md §7.3): how long one stays valid, in days.
INVITE_DEFAULT_DAYS = env.int("INVITE_DEFAULT_DAYS", 14)
INVITE_MAX_DAYS = env.int("INVITE_MAX_DAYS", 60)

# --- Public sharing (permissions.md §6.5, §6.6; work-order item 38, D-420) -------------------
# Public trip pages and profiles (/t/, /u/, /pm/; travel.public). On in development and lanes; off
# in production until Adam turns it on (docs/go-live.md "Public sharing"). Off, the pages answer
# 404 and nobody can turn sharing on. Even on, a server without DEBUG answers them only once
# TRAVEL_PUBLIC_SCOPE is `all` (go-live), and a DEBUG server never on a public host name.
# compose passes an empty value for "unset", which means the default here.
TRAVEL_PUBLIC_SHARING = (
    env.bool("TRAVEL_PUBLIC_SHARING")
    if env.str("TRAVEL_PUBLIC_SHARING", "")
    else not TRAVEL_PRODUCTION
)
# Privacy zones (Q-11, D-25): every public route is cut this far around every home of everyone
# on the trip. One setting for the whole server; `migrate` copies it into the database, where the
# snapshot builder reads it, and changing it rebuilds every public page.
TRAVEL_PRIVACY_ZONE_RADIUS_M = env.int("TRAVEL_PRIVACY_ZONE_RADIUS_M", 1000)
MIN_PRIVACY_ZONE_RADIUS_M = 200  # public_publicsettings refuses less too
# Per-address limits on the public pages (per minute): pages, and photo files (a page shows a
# few dozen thumbnails).
PUBLIC_PAGE_RATE_PER_IP = env.int("PUBLIC_PAGE_RATE_PER_IP", 60)
PUBLIC_MEDIA_RATE_PER_IP = env.int("PUBLIC_MEDIA_RATE_PER_IP", 600)

# --- Email (auth.md §7.4): generic SMTP shared with Authentik; Mailpit in development -------
SMTP_HOST = env.str("SMTP_HOST", "")
# Without a host nothing is sent (the dummy backend); production refuses that while request
# access is on. Tests swap every mailer for the in-memory one.
MAILERS = {
    "default": (
        {
            "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
            "OPTIONS": {
                "host": SMTP_HOST,
                "port": env.int("SMTP_PORT", 587),
                "username": env.str("SMTP_USER", ""),
                "password": env.str("SMTP_PASSWORD", ""),
                "use_tls": env.bool("SMTP_USE_TLS", True),
                "timeout": env.int("SMTP_TIMEOUT", 15),
            },
        }
        if SMTP_HOST
        else {"BACKEND": "django.core.mail.backends.dummy.EmailBackend"}
    )
}
DEFAULT_FROM_EMAIL = env.str("SMTP_FROM", "noreply@adamcasada.com")
SERVER_EMAIL = DEFAULT_FROM_EMAIL

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# Built SPA (production image): files live in SPA_ROOT/app/ and are served at /app/ by WhiteNoise.
SPA_ROOT = Path(env.str("SPA_ROOT", str(BASE_DIR / "spa_root")))
if SPA_ROOT.exists():
    WHITENOISE_ROOT = SPA_ROOT
WHITENOISE_MIMETYPES = {".webmanifest": "application/manifest+json"}
# Vite's content-hashed bundles never change under their name: cache them for good (WhiteNoise
# sends ten years, immutable). Its own default only covers collectstatic's hashed names.
# Everything else under the SPA root (index.html, sw.js, the manifest) keeps the short max-age so
# a release reaches the installed PWA within a minute. `-<8 hash chars>.<ext>` is Vite's naming.
_HASHED_ASSET = re.compile(r"^/app/assets/.+-[A-Za-z0-9_-]{8}\.[A-Za-z0-9]+$")


def WHITENOISE_IMMUTABLE_FILE_TEST(_path: str, url: str) -> bool:
    return _HASHED_ASSET.match(url) is not None


# Bulk storage on the HDD: raw import files, photo derivatives, backup outbox.
BULK_DIR = Path(env.str("TRAVEL_BULK_DIR_IN_CONTAINER", "/bulk"))
# Uploads (PLAN.md D-33): 32 MiB chunks stay well under Cloudflare's 100 MB request limit.
TRAVEL_UPLOAD_CHUNK_BYTES = env.int("TRAVEL_UPLOAD_CHUNK_BYTES", 32 * 1024 * 1024)
TRAVEL_UPLOAD_MAX_BYTES = env.int("TRAVEL_UPLOAD_MAX_BYTES", 2 * 1024**3)
TRAVEL_USER_QUOTA_BYTES = env.int("TRAVEL_USER_QUOTA_BYTES", 20 * 1024**3)
# Basic photos (photos.md §16.1, D-220): the largest upload, and the most pixels the worker
# decodes (a 48 MP phone photo fits; JPEGs are decoded at a reduced scale first, so a larger
# JPEG passes if its reduced decode fits). Everything above is refused, never resized.
TRAVEL_PHOTO_MAX_BYTES = env.int("TRAVEL_PHOTO_MAX_BYTES", 40 * 1024 * 1024)
TRAVEL_PHOTO_MAX_PIXELS = env.int("TRAVEL_PHOTO_MAX_PIXELS", 64_000_000)

# The companion app's upload tokens (D-290): requests per minute per token and per address, and
# live tokens per account. A photo takes about five requests (start, one or two 32 MiB chunks,
# complete, a status poll or two).
UPLOAD_TOKEN_RATE_PER_TOKEN = env.int("UPLOAD_TOKEN_RATE_PER_TOKEN", 300)
UPLOAD_TOKEN_RATE_PER_IP = env.int("UPLOAD_TOKEN_RATE_PER_IP", 600)
UPLOAD_TOKEN_MAX_PER_USER = env.int("UPLOAD_TOKEN_MAX_PER_USER", 10)

# --- Security -------------------------------------------------------------------------------
SESSION_COOKIE_SECURE = env.bool("DJANGO_SECURE_COOKIES", True)
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = env.int("DJANGO_SESSION_AGE", 60 * 60 * 24 * 14)
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
# Cloudflare terminates TLS: it sets X-Forwarded-Proto to the visitor's scheme (overwriting any
# value the client sent) and cloudflared passes it on. Behind it the app is HTTPS-only: plain
# HTTP is redirected (the container's own health check excepted) and HSTS is on.
BEHIND_TLS_PROXY = env.bool("DJANGO_BEHIND_TLS_PROXY", False)
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https") if BEHIND_TLS_PROXY else None
# The redirect to HTTPS is travel.core.exposure.HttpsRedirectMiddleware's (the container's own
# /healthz excepted), so Django's own stays off: it can't exempt plain HTTP on localhost, which
# the pre-exposure sign-in over an SSH port-forward needs (G-4, D-103). Public host names and
# every request through the tunnel are still redirected.
TRAVEL_SSL_REDIRECT = env.bool("DJANGO_SSL_REDIRECT", BEHIND_TLS_PROXY)
SECURE_SSL_REDIRECT = False
SECURE_HSTS_SECONDS = env.int("DJANGO_HSTS_SECONDS", 365 * 24 * 3600 if BEHIND_TLS_PROXY else 0)
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
# Not on the browsers' preload list on purpose (a commitment that is slow to undo), so Django's
# reminder about SECURE_HSTS_PRELOAD is silenced, and W008 (SECURE_SSL_REDIRECT off) because
# HttpsRedirectMiddleware redirects instead (production_problems requires it); `check --deploy`
# must otherwise pass (D-96).
SILENCED_SYSTEM_CHECKS = ["security.W021", "security.W008"]
# Email is optional (docs/go-live.md "Email"): without SMTP_HOST the dummy backend sends nothing
# on purpose, and production_problems refuses the features that need mail (request access).
# Django 6.1's mail.E001 would otherwise fail `check --deploy` and the smoke test (D-490).
if not SMTP_HOST:
    SILENCED_SYSTEM_CHECKS.append("mail.E001")
# The default request body limit (Django's own default, 2.5 MiB). The upload-chunk and tracker
# endpoints have their own (travel.core.bodylimit, F-2): chunks are read with request.read(),
# which this setting doesn't cover.
DATA_UPLOAD_MAX_MEMORY_SIZE = env.int("DATA_UPLOAD_MAX_MEMORY_SIZE", 2621440)

# The basemap's host (OpenFreeMap; frontend/src/config.ts names its style): the only third
# party the app's pages and the public trip map (item 39) load anything from, and the fallback
# outside a self-hosted extract (below).
BASEMAP_ORIGIN = "https://tiles.openfreemap.org"
# Self-hosted regional basemap (item 46c, D-480, docs/basemap.md): PMTiles archives, fonts and
# sprites under /bulk/reference/basemap, served from this origin at /basemap/ (members only),
# so no new CSP host. Off until Adam turns it on; OpenFreeMap stays the default.
BASEMAP_SELF_HOSTED = env.bool("TRAVEL_BASEMAP", False)
BASEMAP_DIR = Path(env.str("TRAVEL_BASEMAP_DIR", str(BULK_DIR / "reference" / "basemap")))
# Outside the extract: "hosted" falls back to OpenFreeMap (the viewport then goes to it, as
# today), "none" never asks a third party (the map is empty there beyond the world layer).
BASEMAP_FALLBACK = env.str("TRAVEL_BASEMAP_FALLBACK", "hosted")
# Public trip pages (anonymous visitors) use the self-hosted basemap only when this is on too:
# it opens /pm/basemap/ (rate-limited, no login) on the internet.
BASEMAP_PUBLIC = env.bool("TRAVEL_BASEMAP_PUBLIC", False)
PUBLIC_BASEMAP_RATE_PER_IP = env.int("PUBLIC_BASEMAP_RATE_PER_IP", 1200)  # per minute
SECURE_CSP = {
    "default-src": ["'self'"],
    "script-src": ["'self'"],
    "style-src": ["'self'", "'unsafe-inline'"],  # MapLibre sets inline styles
    "img-src": ["'self'", "data:", "blob:", BASEMAP_ORIGIN],
    "connect-src": ["'self'", BASEMAP_ORIGIN],
    "font-src": ["'self'", BASEMAP_ORIGIN],
    "worker-src": ["'self'", "blob:"],
    "frame-ancestors": ["'none'"],
    "base-uri": ["'self'"],
    "form-action": ["'self'"],
}
# Sign-out is a form POST that redirects to the provider's end-session page; Chrome applies
# form-action to that redirect, so the provider's origin must be allowed.
if OIDC_ISSUER:
    from urllib.parse import urlsplit

    _issuer = urlsplit(OIDC_ISSUER)
    SECURE_CSP["form-action"].append(f"{_issuer.scheme}://{_issuer.netloc}")

# --- Logging --------------------------------------------------------------------------------
# Every line goes through a redacting formatter (device tokens, token query parameters,
# Authorization values; travel/core/logredact.py). Django's own handlers are replaced: its
# `mail_admins` would send request details, and runserver's request log prints raw URLs.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "plain": {
            "()": "travel.core.logredact.RedactingFormatter",
            "format": "%(asctime)s %(levelname)s %(name)s %(message)s",
        },
        "django.server": {
            "()": "travel.core.logredact.RedactingServerFormatter",
            "format": "[{server_time}] {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "plain"},
        "django.server": {"class": "logging.StreamHandler", "formatter": "django.server"},
    },
    "root": {"handlers": ["console"], "level": env.str("LOG_LEVEL", "INFO")},
    "loggers": {
        "django": {"handlers": [], "level": "INFO", "propagate": True},
        "django.server": {"handlers": ["django.server"], "level": "INFO", "propagate": False},
        "django.db.backends": {"level": "WARNING"},
    },
}

# --- Exposure checks -------------------------------------------------------------------------
if BASEMAP_FALLBACK not in ("hosted", "none"):
    raise ImproperlyConfigured("TRAVEL_BASEMAP_FALLBACK must be 'hosted' or 'none'")
if TRAVEL_PUBLIC_SCOPE not in ("tracker", "all"):
    raise ImproperlyConfigured("TRAVEL_PUBLIC_SCOPE must be 'tracker' or 'all'")
if IDENTITY_PROVISIONER not in ("stub", "manual"):
    raise ImproperlyConfigured("IDENTITY_PROVISIONER must be 'stub' or 'manual'")
if TRAVEL_PRIVACY_ZONE_RADIUS_M < MIN_PRIVACY_ZONE_RADIUS_M:
    raise ImproperlyConfigured(
        f"TRAVEL_PRIVACY_ZONE_RADIUS_M must be at least {MIN_PRIVACY_ZONE_RADIUS_M} (metres)"
    )
if TRAVEL_CANONICAL_HOST and TRAVEL_CANONICAL_HOST not in TRAVEL_PUBLIC_HOSTS:
    raise ImproperlyConfigured("TRAVEL_CANONICAL_HOST must be one of TRAVEL_PUBLIC_HOSTS")
if TRAVEL_PRODUCTION or TRAVEL_INGEST_ONLY:
    # Servers facing the internet refuse to start without production settings (fail closed).
    from travel.core.exposure import production_problems

    _problems = production_problems(globals())
    if _problems:
        _which = "TRAVEL_INGEST_ONLY" if TRAVEL_INGEST_ONLY else "TRAVEL_PRODUCTION"
        raise ImproperlyConfigured(f"{_which}: " + "; ".join(_problems))
