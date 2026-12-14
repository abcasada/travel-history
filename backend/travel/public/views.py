"""The public renderer (permissions.md §6.5; items 38 and 39, D-420, D-440): `/t/<slug>`, its
map's lines `/t/<slug>/map`, `/u/<profile>`, `/u/<profile>/<slug>`, `/pm/<id>/<size>` and a
profile's picture `/pm/<id>/avatar`.

It reads only the snapshot tables, and only through the `public` database alias inside a
transaction that first switches to the `travel_public` role (`SET LOCAL ROLE`), which can read
nothing else: even a bug here can't reach a private column. The transaction is rolled back (it
only reads), which also undoes the role switch. No session or cookie (PublicPagesMiddleware),
noindex (unless the owner let a profile and its listed trips be indexed), no referrer, a strict
CSP (a trip page may run only the map script from this origin and load the basemap; the rest
run no script), per-address rate limits, and nothing at all unless public pages are on
(`sharing.pages_on`: the switch, and scope `all` or a DEBUG server).
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from functools import wraps

from django.conf import settings
from django.db import connections, transaction
from django.http import FileResponse, HttpRequest, HttpResponse, JsonResponse
from django.http.response import HttpResponseBase
from django.template.loader import render_to_string
from django.views.decorators.csp import csp_override
from django.views.decorators.http import require_safe

from travel.core import ratelimit
from travel.core.exposure import not_found as bare_not_found
from travel.geo import basemap
from travel.media import store

from . import svg
from .assets import MapAssets, map_assets
from .models import PublicMediaFile, PublicProfileSnapshot, PublicTripSnapshot
from .sharing import pages_on

PUBLIC_ALIAS = "public"
PUBLIC_ROLE = "travel_public"
SLUG = re.compile(r"^[A-Za-z0-9_-]{22}$")
PROFILE = re.compile(r"^[a-z0-9-]{3,40}$")
TIME = re.compile(r"^\d{2}:\d{2}$")
SIZES = ("thumb", "display")
AVATAR = "avatar"
NOINDEX = "noindex, nofollow"
# The owner opted in (D-440): indexed and followed, but no cached copy that would outlive the
# page when it is withdrawn.
INDEXABLE = "index, follow, noarchive"

PAGE_CSS = (
    "body{font-family:system-ui,sans-serif;max-width:52rem;margin:2rem auto;padding:0 1rem;"
    "line-height:1.5;color:#1f2933;background:#fff}"
    "h1{margin-bottom:.2rem}.muted{color:#52606d;font-size:.9rem}"
    "figure{margin:1.5rem 0}figure svg{width:100%;height:auto;border-radius:.4rem}"
    "figcaption{color:#52606d;font-size:.8rem}"
    ".photos{display:flex;flex-wrap:wrap;gap:.5rem}.photos img{height:9rem;width:auto;"
    "border-radius:.3rem}blockquote{margin:1rem 0;padding:.2rem 1rem;border-left:3px solid "
    "#cbd2d9}ol,ul{padding-left:1.3rem}a{color:#1d4ed8}"
    ".map{height:26rem;border-radius:.4rem}[hidden]{display:none!important}"
    ".avatar{width:6rem;height:6rem;border-radius:50%;object-fit:cover;float:right;"
    "margin:0 0 1rem 1rem}"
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


def trip_csp(assets: MapAssets | None) -> dict:
    """A trip page's CSP: PUBLIC_CSP, plus, with the map, scripts and styles from this origin
    only (no inline script, no eval) and the basemap's tiles, styles and glyphs from its host
    (D-440). The DEBUG dev fallback also lets Vite's dev server inject its styles."""
    if assets is None:
        return PUBLIC_CSP
    # With the self-hosted basemap on for visitors (D-480) the page asks the hosted one only
    # where the extract ends, and never when the fallback is "none".
    own = basemap.info(public=True)
    hosts = [] if own["enabled"] and own["fallback"] == "none" else [settings.BASEMAP_ORIGIN]
    csp = {
        **PUBLIC_CSP,
        "script-src": ["'self'"],
        "style-src": ["'self'", *PUBLIC_CSP["style-src"]],
        "img-src": ["'self'", "data:", "blob:", *hosts],
        "connect-src": ["'self'", *hosts],
        "worker-src": ["'self'", "blob:"],
    }
    if assets.dev:
        csp["style-src"] = ["'self'", "'unsafe-inline'"]
        csp["connect-src"] = [*csp["connect-src"], "ws:", "wss:"]
    return csp


MEDIA_CACHE_CONTROL = "private, max-age=600"


def _page_rate() -> ratelimit.Rate:
    return ratelimit.Rate(limit=settings.PUBLIC_PAGE_RATE_PER_IP, period=60)


def _media_rate() -> ratelimit.Rate:
    return ratelimit.Rate(limit=settings.PUBLIC_MEDIA_RATE_PER_IP, period=60)


def _basemap_rate() -> ratelimit.Rate:
    return ratelimit.Rate(limit=settings.PUBLIC_BASEMAP_RATE_PER_IP, period=60)


@contextmanager
def public_reads() -> Iterator[None]:
    """Reads as `travel_public` on the `public` alias; always rolled back."""
    with transaction.atomic(using=PUBLIC_ALIAS):
        with connections[PUBLIC_ALIAS].cursor() as cursor:
            cursor.execute(f"SET LOCAL ROLE {PUBLIC_ROLE}")
        yield
        transaction.set_rollback(True, using=PUBLIC_ALIAS)


def _headers(
    response: HttpResponse, cache: str = "no-store", robots: str = NOINDEX
) -> HttpResponse:
    response["X-Robots-Tag"] = robots
    response["Referrer-Policy"] = "no-referrer"
    response["Cache-Control"] = cache
    return response


def not_found() -> HttpResponse:
    return _headers(bare_not_found())


def _page(template: str, context: dict, robots: str = NOINDEX) -> HttpResponse:
    html = render_to_string(template, {**context, "css": PAGE_CSS, "robots": robots})
    return _headers(HttpResponse(html, content_type="text/html; charset=utf-8"), robots=robots)


def _trip_page(context: dict, robots: str = NOINDEX) -> HttpResponse:
    assets = map_assets() if context["map"] else None
    own = basemap.info(public=True)
    response = _page(
        "public/trip.html",
        {
            **context,
            "map_assets": assets,
            "basemap_json": json.dumps(own) if own["enabled"] else "",
        },
        robots,
    )
    response._csp_config = trip_csp(assets)  # type: ignore[attr-defined]  # what django.views.decorators.csp sets
    return response


def format_dates(start: dt.date, end: dt.date, precision: str) -> str:
    """Dates at the trip's own precision, never times (Q-11)."""
    if precision == "year":
        return str(start.year) if start.year == end.year else f"{start.year}\u2013{end.year}"
    if precision in ("month", "approximate"):
        first = f"{start:%B %Y}"
        last = f"{end:%B %Y}"
        text = first if first == last else f"{first} \u2013 {last}"
        return f"About {text}" if precision == "approximate" else text
    first = f"{start.day} {start:%B %Y}"
    if start == end:
        return first
    return f"{first} \u2013 {end.day} {end:%B %Y}"


def _trip_context(snap: PublicTripSnapshot) -> dict:
    lines = [list(line.coords) for line in snap.geometry] if snap.geometry else []  # type: ignore[attr-defined]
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
                {
                    "label": str(s.get("label", "")),
                    "date": s.get("date"),
                    "times": _stop_times(s.get("arrive_time"), s.get("depart_time")),
                }
                for s in snap.stops
            ],
            "notes": [
                {"author": n.get("author"), "body": str(n.get("body", ""))} for n in snap.notes
            ],
            "attribution": [str(a) for a in snap.attribution],
        },
        "map": svg.render(lines, snap.legs),
        "slug": snap.slug,
        "photos": [{"id": p["id"], "width": p["width"], "height": p["height"]} for p in photos],
        "profile": profile,
    }


def _csp_unless_set(config: dict):
    """PUBLIC_CSP for every answer (errors and rate limits too) unless the view chose its own."""

    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            response = view(request, *args, **kwargs)
            if getattr(response, "_csp_config", None) is None:
                response._csp_config = config
            return response

        return wrapped

    return decorator


def _stop_times(arrive: object, depart: object) -> str:
    """The stop's local times, only present when the owner chose to show them (Q-11)."""
    times = [str(t) for t in (arrive, depart) if isinstance(t, str) and TIME.match(t)]
    if len(times) == 2 and times[0] != times[1]:
        return f"{times[0]}\u2013{times[1]}"
    return times[0] if times else ""


def _profile_robots(row: PublicProfileSnapshot | None) -> str:
    return INDEXABLE if row is not None and row.indexable else NOINDEX


@require_safe
@_csp_unless_set(PUBLIC_CSP)
@ratelimit.limit("public-page", _page_rate)
def trip_page(request: HttpRequest, slug: str) -> HttpResponse:
    """An unlisted link, or a listed trip by its own link: never indexed (a listed trip's
    indexable address is the one under its owner's profile)."""
    if not pages_on() or not SLUG.match(slug):
        return not_found()
    with public_reads():
        snap = PublicTripSnapshot.objects.using(PUBLIC_ALIAS).filter(slug=slug).first()
        if snap is None:
            return not_found()
        context = _trip_context(snap)
    return _trip_page(context)


@require_safe
@csp_override(PUBLIC_CSP)
@ratelimit.limit("public-media", _media_rate)
def trip_map_data(request: HttpRequest, slug: str) -> HttpResponse:
    """The map's lines as GeoJSON, from the snapshot alone: each published line with its leg's
    mode (line colour only, D-36), nothing else (D-440)."""
    if not pages_on() or not SLUG.match(slug):
        return not_found()
    with public_reads():
        snap = (
            PublicTripSnapshot.objects.using(PUBLIC_ALIAS)
            .filter(slug=slug)
            .only("geometry", "legs")
            .first()
        )
        if snap is None:
            return not_found()
        lines = [list(line.coords) for line in snap.geometry] if snap.geometry else []  # type: ignore[attr-defined]
        legs = list(snap.legs)
    features = []
    for leg in legs:
        mode = str(leg.get("mode"))
        mode = mode if mode in svg.STYLES else "other"
        first, count = int(leg.get("first", 0)), int(leg.get("count", 0))
        for line in lines[first : first + count]:
            if len(line) < 2:
                continue
            features.append(
                {
                    "type": "Feature",
                    "properties": {"mode": mode},
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[round(x, 6), round(y, 6)] for x, y in line],
                    },
                }
            )
    response = JsonResponse(
        {"type": "FeatureCollection", "features": features},
        content_type="application/geo+json",
    )
    response["X-Content-Type-Options"] = "nosniff"
    return _headers(response)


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
            "profile": {
                "slug": row.slug,
                "display_name": row.display_name,
                "bio": row.bio,
                "avatar": row.avatar_id,
            },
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
        robots = _profile_robots(row)
    return _page("public/profile.html", context, robots)


@require_safe
@_csp_unless_set(PUBLIC_CSP)
@ratelimit.limit("public-page", _page_rate)
def profile_trip_page(request: HttpRequest, profile: str, slug: str) -> HttpResponse:
    if not pages_on() or not PROFILE.match(profile) or not SLUG.match(slug):
        return not_found()
    with public_reads():
        row = (
            PublicProfileSnapshot.objects.using(PUBLIC_ALIAS)
            .filter(slug=profile, trips__contains=[{"slug": slug}])
            .only("indexable")
            .first()
        )
        snap = PublicTripSnapshot.objects.using(PUBLIC_ALIAS).filter(slug=slug).first()
        if row is None or snap is None or snap.mode != "listed":
            return not_found()
        context = _trip_context(snap)
        robots = _profile_robots(row)
    return _trip_page(context, robots)


def _file(relative: str) -> HttpResponse:
    path = store.resolve(relative)
    if path is None or not path.is_file():
        return not_found()
    response = FileResponse(path.open("rb"), content_type="image/webp")
    response["Content-Disposition"] = "inline"
    response["X-Content-Type-Options"] = "nosniff"
    return _headers(response, MEDIA_CACHE_CONTROL)  # type: ignore[arg-type]  # a file response


@require_safe
@ratelimit.limit("public-basemap", _basemap_rate)
def basemap_file(request: HttpRequest, relative: str) -> HttpResponseBase:
    """The self-hosted basemap for visitors of a public trip page (D-480): only when public
    pages are on and TRAVEL_BASEMAP_PUBLIC is set (the files are public map data, but this is an
    unauthenticated range server on the internet, so it is rate-limited and off by default)."""
    if not pages_on() or not basemap.info(public=True)["enabled"]:
        return not_found()
    path = basemap.resolve(relative)
    if path is None:
        return not_found()
    response = basemap.serve(request, path, cache_control="public, max-age=300")
    response["X-Robots-Tag"] = NOINDEX
    response["Referrer-Policy"] = "no-referrer"
    return response


@require_safe
@ratelimit.limit("public-media", _media_rate)
def media_file(request: HttpRequest, file_id, size: str) -> HttpResponse:
    """A published photo's stripped re-encode (D-220): only files a snapshot lists; or a
    profile's picture (the stripped thumbnail of its owner's own photo, D-440)."""
    if not pages_on() or (size not in SIZES and size != AVATAR):
        return not_found()
    with public_reads():
        if size == AVATAR:
            relative = (
                PublicProfileSnapshot.objects.using(PUBLIC_ALIAS)
                .filter(avatar_id=file_id)
                .exclude(avatar_path="")
                .values_list("avatar_path", flat=True)
                .first()
            )
        else:
            relative = (
                PublicMediaFile.objects.using(PUBLIC_ALIAS)
                .filter(pk=file_id)
                .values_list(f"{size}_path", flat=True)
                .first()
            )
    if relative is None:
        return not_found()
    return _file(relative)
