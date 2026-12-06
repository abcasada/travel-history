"""Offline names and territory codes for places (item 14a-2, D-170; statistics.md §15.1).

A place's point is looked up in the server's own boundary tables and gazetteer
(`travel.geo.reverse`); nothing leaves the server (D-20, rule 13). The codes feed territory
stats (item 28); the label names a place only when it has no name, so a name the user typed is
never replaced (rule 7).
"""

from __future__ import annotations

from django.utils import timezone

from travel.geo.reverse import ReverseGeocode, reverse_geocode

from .models import Place, Stop


def apply_reverse(place: Place, *, name: bool = True, found: ReverseGeocode | None = None) -> None:
    """Fill the place's codes from its point (not saved). With `name`, an unnamed place gets
    the label ("near Salina, Kansas, United States") and source `geocoded`. A country from the
    boundaries wins over one copied from the gazetteer or an airport; without one, the old
    code stays."""
    found = found or reverse_geocode(place.point.x, place.point.y)
    if found.country is not None:
        place.country_code = found.country.code[:2]
    place.region_code = found.region.code[:16] if found.region else ""
    place.county_geoid = found.county.code[:5] if found.county else ""
    place.near_geonames_id = found.place.geonameid if found.place else None
    place.geocoded_at = timezone.now()
    if name and not place.name.strip() and found.label:
        place.name = found.label[:200]
        place.source = Place.Source.GEOCODED


GEOCODE_FIELDS = (
    "country_code",
    "region_code",
    "county_geoid",
    "near_geonames_id",
    "geocoded_at",
    "name",
    "source",
)


def from_sheet(place: Place) -> bool:
    """A place one of the trip spreadsheet's stops uses: the sheet owns its name (an unnamed
    one stays unnamed, so a re-import doesn't see a changed stop, §28.9)."""
    return Stop.objects.filter(place=place).exclude(sheet_key="").exists()
