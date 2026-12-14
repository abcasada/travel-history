"""The public renderer's URLconf (permissions.md §6.5, api.md "Public"): views that read only
the snapshot tables, as `travel_public` (travel/public/views.py)."""

from django.urls import path

from . import views

urlpatterns = [
    path("t/<str:slug>", views.trip_page, name="public-trip"),
    path("t/<str:slug>/map", views.trip_map_data, name="public-trip-map"),
    path("u/<str:profile>", views.profile_page, name="public-profile"),
    path("u/<str:profile>/<str:slug>", views.profile_trip_page, name="public-profile-trip"),
    path("pm/basemap/<path:relative>", views.basemap_file, name="public-basemap"),
    path("pm/<uuid:file_id>/<str:size>", views.media_file, name="public-media"),
]
