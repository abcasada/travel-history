from django.urls import include, path, re_path

from config.api import api
from travel.accounts import access_views
from travel.accounts import views as auth_views
from travel.core import spa
from travel.core import views as core_views
from travel.geo import basemap_views
from travel.tracking import views as tracking_views

urlpatterns = [
    path("", auth_views.landing_view, name="landing"),
    path("healthz", core_views.healthz, name="healthz"),
    path("auth/login", auth_views.login_view, name="auth-login"),
    path("auth/callback", auth_views.callback_view, name="auth-callback"),
    path("auth/logout", auth_views.logout_view, name="auth-logout"),
    path("auth/reauth", auth_views.reauth_view, name="auth-reauth"),
    # Public (auth.md §7.6): 404 while TRAVEL_REQUEST_ACCESS is off.
    path("request-access", access_views.request_access_view, name="request-access"),
    # A personal invite link (auth.md §7.3, item 37): the same form, filled in. 404 while off.
    path("invite/<str:token>", access_views.invite_view, name="invite"),
    # Tracker ingestion: device tokens, not sessions (PLAN.md §9.1). Before the JSON API, whose
    # prefix they share. A trailing slash is accepted: some apps add one.
    re_path(r"^api/v1/ingest/owntracks/?$", tracking_views.owntracks, name="ingest-owntracks"),
    re_path(r"^api/v1/ingest/overland/?$", tracking_views.overland, name="ingest-overland"),
    path("api/v1/", api.urls),
    # The self-hosted basemap (item 46c): ranges of PMTiles archives, glyphs, sprites; members only.
    path("basemap/<path:relative>", basemap_views.basemap_file, name="basemap-file"),
    # Public pages (permissions.md §6.5): their own URLconf, reading only the snapshot tables as
    # travel_public; 404 unless public pages are on (travel.public.sharing.pages_on).
    path("", include("travel.public.urls")),
    re_path(r"^app/(?P<path>.*)$", spa.spa_index, name="spa"),
]
