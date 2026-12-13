"""The public renderer (permissions.md §6.5; item 38, D-420): `/t/<slug>`, `/u/<profile>`,
`/u/<profile>/<slug>` and `/pm/<id>/<size>`.

It reads only the snapshot tables, and only through the `public` database alias inside a
transaction that first switches to the `travel_public` role (`SET LOCAL ROLE`), which can read
nothing else: even a bug here can't reach a private column. The transaction is rolled back (it
only reads), which also undoes the role switch. No session or cookie (PublicPagesMiddleware),
noindex, no referrer, a strict CSP without script, per-address rate limits, and nothing at all
unless public pages are on (`sharing.pages_on`: the switch, and scope `all` or a DEBUG server).
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import re
from contextlib import contextmanager
from collections.abc import Iterator

from django.conf import settings
from django.db import connections, transaction
from django.http import FileResponse, HttpRequest, HttpResponse
from django.template.loader import render_to_string
from django.views.decorators.csp import csp_override
from django.views.decorators.http import require_safe

from travel.core import ratelimit
from travel.core.exposure import not_found as bare_not_found
from travel.media import store

from . import svg
from .models import PublicMediaFile, PublicProfileSnapshot, PublicTripSnapshot
from .sharing import pages_on

PUBLIC_ALIAS = "public"
PUBLIC_ROLE = "travel_public"
SLUG = re.compile(r"^[A-Za-z0-9_-]{22}$")
PROFILE = re.compile(r"^[a-z0-9-]{3,40}$")
SIZES = ("thumb", "display")

PAGE_CSS = (
    "body{font-family:system-ui,sans-serif;max-width:52rem;margin:2rem auto;padding:0 1rem;"
    "line-height:1.5;color:#1f2933;background:#fff}"
    "h1{margin-bottom:.2rem}.muted{color:#52606d;font-size:.9rem}"
    "figure{margin:1.5rem 0}figure svg{width:100%;height:auto;border-radius:.4rem}"
    "figcaption{color:#52606d;font-size:.8rem}"
    ".photos{display:flex;flex-wrap:wrap;gap:.5rem}.photos img{height:9rem;width:auto;"
    "border-radius:.3rem}blockquote{margin:1rem 0;padding:.2rem 1rem;border-left:3px solid "
    "#cbd2d9}ol,ul{padding-left:1.3rem}a{color:#1d4ed8}"
    "@media (prefers-color-scheme:dark){body{background:#111827;color:#e5e7eb}"
    ".muted,figcaption{color:#9ca3af}a{color:#93c5fd}}"
)
_CSS_HASH = base64.b64encode(hashlib.sha256(PAGE_CSS.encode()).digest()).decode()
# No script at all; images only from here; the one inline style block by its hash.
PUBLIC_CSP = {
    "default-src": ["'none'"],
    "img-src": ["'self'"],
    "style-src": [f"'sha256-{_CSS_HASH}'"],
    "frame-ancestors": ["'none'"],
    "base-uri": ["'none'"],
    "form-action": ["'none'"],
}
MEDIA_CACHE_CONTROL = "private, max-age=600"


def _page_rate() -> ratelimit.Rate:
    return ratelimit.Rate(limit=settings.PUBLIC_PAGE_RATE_PER_IP, period=60)


def _media_rate() -> ratelimit.Rate:
    return ratelimit.Rate(limit=settings.PUBLIC_MEDIA_RATE_PER_IP, period=60)


@contextmanager
def public_reads() -> Iterator[None]:
    """Reads as `travel_public` on the `public` alias; always rolled back."""
    with transaction.atomic(using=PUBLIC_ALIAS):
        with connections[PUBLIC_ALIAS].cursor() as cursor:
            cursor.execute(f"SET LOCAL ROLE {PUBLIC_ROLE}")
        yield
        transaction.set_rollback(True, using=PUBLIC_ALIAS)


def _headers(response: HttpResponse, cache: str = "no-store") -> HttpResponse:
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Referrer-Policy"] = "no-referrer"
    response["Cache-Control"] = cache
    return response


def not_found() -> HttpResponse:
    return _headers(bare_not_found())


def _page(template: str, context: dict) -> HttpResponse:
    html = render_to_string(template, {**context, "css": PAGE_CSS})
    return _headers(HttpResponse(html, content_type="text/html; charset=utf-8"))


def format_dates(start: dt.date, end: dt.date, precision: str) -> str:
    """Dates at the trip's own precision, never times (Q-11)."""
    if precision == "year":
        return str(start.year) if start.year == end.year else f"{start.year}–{end.year}"
    if precision in ("month", "approximate"):
        first = f"{start:%B %Y}"
        last = f"{end:%B %Y}"
        text = first if first == last else f"{first} – {last}"
        return f"About {text}" if precision == "approximate" else text
    first = f"{start.day} {start:%B %Y}"
    if start == end:
        return first
    return f"{first} – {end.day} {end:%B %Y}"


def _trip_context(snap: PublicTripSnapshot) -> dict:
    lines = [list(line.coords) for line in snap.geometry] if snap.geometry else []
    photos = list(
        PublicMediaFile.objects.using(PUBLIC_ALIAS)
        .filter(snapshot_id=snap.pk)
        .order_by("position")
        .values("id", "width", "height")
    )
    profile = None
    if snap.mode == "listed":
        profile = (
            PublicProfileSnapshot.objects.using(PUBLIC_ALIAS)
            .filter(trips__contains=[{"slug": snap.slug}])
            .values("slug", "display_name")
            .first()
        )
    return {
        "trip": {
            "title": snap.title,
            "description": snap.description,
            "dates": format_dates(snap.start_date, snap.end_date, snap.date_precision),
            "participants": [str(name) for name in snap.participants],
            "stops": [
                {"label": str(s.get("label", "")), "date": s.get("date")} for s in snap.stops
            ],
            "notes": [
                {"author": n.get("author"), "body": str(n.get("body", ""))} for n in snap.notes
            ],
            "attribution": [str(a) for a in snap.attribution],
        },
        "map": svg.render(lines, snap.legs),
        "photos": [
            {"id": p["id"], "width": p["width"], "height": p["height"]} for p in photos
        ],
        "profile": profile,
    }


@require_safe
@csp_override(PUBLIC_CSP)
@ratelimit.limit("public-page", _page_rate)
def trip_page(request: HttpRequest, slug: str) -> HttpResponse:
    if not pages_on() or not SLUG.match(slug):
        return not_found()
    with public_reads():
        snap = PublicTripSnapshot.objects.using(PUBLIC_ALIAS).filter(slug=slug).first()
        if snap is None:
            return not_found()
        context = _trip_context(snap)
    return _page("public/trip.html", context)


@require_safe
@csp_override(PUBLIC_CSP)
@ratelimit.limit("public-page", _page_rate)
def profile_page(request: HttpRequest, profile: str) -> HttpResponse:
    if not pages_on() or not PROFILE.match(profile):
        return not_found()
    with public_reads():
        row = PublicProfileSnapshot.objects.using(PUBLIC_ALIAS).filter(slug=profile).first()
        if row is None:
            return not_found()
        context = {
            "profile": {"slug": row.slug, "display_name": row.display_name, "bio": row.bio},
            "trips": [
                {
                    "slug": str(t.get("slug", "")),
                    "title": str(t.get("title", "")),
                    "dates": format_dates(
                        dt.date.fromisoformat(t["start_date"]),
                        dt.date.fromisoformat(t["end_date"]),
                        str(t.get("date_precision", "day")),
                    ),
                }
                for t in row.trips
                if SLUG.match(str(t.get("slug", "")))
            ],
        }
    return _page("public/profile.html", context)


@require_safe
@csp_override(PUBLIC_CSP)
@ratelimit.limit("public-page", _page_rate)
def profile_trip_page(request: HttpRequest, profile: str, slug: str) -> HttpResponse:
    if not pages_on() or not PROFILE.match(profile) or not SLUG.match(slug):
        return not_found()
    with public_reads():
        listed = (
            PublicProfileSnapshot.objects.using(PUBLIC_ALIAS)
            .filter(slug=profile, trips__contains=[{"slug": slug}])
            .exists()
        )
        snap = PublicTripSnapshot.objects.using(PUBLIC_ALIAS).filter(slug=slug).first()
        if not listed or snap is None or snap.mode != "listed":
            return not_found()
        context = _trip_context(snap)
    return _page("public/trip.html", context)


@require_safe
@ratelimit.limit("public-media", _media_rate)
def media_file(request: HttpRequest, file_id, size: str) -> HttpResponse:
    """A published photo's stripped re-encode (D-220): only files a snapshot lists."""
    if not pages_on() or size not in SIZES:
        return not_found()
    with public_reads():
        row = (
            PublicMediaFile.objects.using(PUBLIC_ALIAS)
            .filter(pk=file_id)
            .values("display_path", "thumb_path")
            .first()
        )
    if row is None:
        return not_found()
    path = store.resolve(row[f"{size}_path"])
    if path is None or not path.is_file():
        return not_found()
    response = FileResponse(path.open("rb"), content_type="image/webp")
    response["Content-Disposition"] = "inline"
    response["X-Content-Type-Options"] = "nosniff"
    return _headers(response, MEDIA_CACHE_CONTROL)
