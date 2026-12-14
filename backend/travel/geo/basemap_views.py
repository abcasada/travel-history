"""`/basemap/…`: the self-hosted basemap's archives, glyphs and sprites for signed-in members
(item 46c, D-480). Behind the login wall like everything else; the public trip pages' copy is
`/pm/basemap/…` (travel/public/views.py), off unless TRAVEL_BASEMAP_PUBLIC is set."""

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.http.response import HttpResponseBase
from django.views.decorators.http import require_safe

from . import basemap

ARCHIVE_CACHE = "private, max-age=300"
ASSET_CACHE = "private, max-age=86400"


def not_found() -> HttpResponse:
    return HttpResponse("not found", status=404, content_type="text/plain")


@require_safe
def basemap_file(request: HttpRequest, relative: str) -> HttpResponseBase:
    if not settings.BASEMAP_SELF_HOSTED:
        return not_found()
    path = basemap.resolve(relative)
    if path is None:
        return not_found()
    cache = ARCHIVE_CACHE if path.suffix == ".pmtiles" else ASSET_CACHE
    return basemap.serve(request, path, cache_control=cache)
