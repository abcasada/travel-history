"""Gazetteer search for the stop editor ("find a city", D-94). Runs entirely on the server's
own copy of GeoNames: no place name a user types leaves the server (D-20, rule 13)."""

from django.db.models import Case, IntegerField, Q, Value, When
from ninja import Field, Query, Router, Schema
from ninja.errors import HttpError

from travel.core import policy, ratelimit

from . import basemap, gazetteer
from .models import Airline
from .reverse import reverse_geocode

router = Router(tags=["reference"])


class GazetteerPlaceOut(Schema):
    id: int  # GeoNames id
    name: str
    admin1: str  # state or province name ("" if unknown)
    admin1_code: str
    country_code: str
    country: str
    population: int
    feature_code: str
    timezone: str
    lon: float
    lat: float


class PlaceSearchIn(Schema):
    q: str = Field(min_length=2, max_length=64, description='city name, optionally ", state"')
    limit: int = Field(20, ge=1, le=50)


@router.get("/reference/places", response=list[GazetteerPlaceOut], operation_id="searchPlaces")
def search_places(request, params: Query[PlaceSearchIn]):
    """Cities and towns whose name starts with `q`, most populous first; "Paris, TX" narrows
    by state or country."""
    if not policy.is_family(request.user):
        raise HttpError(403, "not allowed")
    return [
        {
            "id": p.geonameid,
            "name": p.name,
            "admin1": p.admin1_name,
            "admin1_code": p.admin1_code,
            "country_code": p.country_code,
            "country": p.country_name,
            "population": p.population,
            "feature_code": p.feature_code,
            "timezone": p.timezone,
            "lon": p.point.x,
            "lat": p.point.y,
        }
        for p in gazetteer.search(params.q, params.limit)
    ]


# --- Reverse geocoding (a stop's suggested name; item 14a-2, D-170) ----------------------------

# The stop editor asks once per chosen point; this only stops a runaway client.
REVERSE_RATE = ratelimit.Rate(limit=60, period=60)


class ReverseIn(Schema):
    lon: float = Field(ge=-180, le=180)
    lat: float = Field(ge=-90, le=90)


class AreaOut(Schema):
    code: str = Field(description="ISO 3166-1 alpha-2, ISO 3166-2, or a US county's GEOID")
    name: str


class NearbyPlaceOut(Schema):
    id: int  # GeoNames id
    name: str
    admin1: str
    country_code: str
    country: str
    distance_m: float


class ReverseOut(Schema):
    label: str = Field(description='"near <town>, <state>, <country>"; "" at sea')
    country: AreaOut | None
    region: AreaOut | None
    county: AreaOut | None
    place: NearbyPlaceOut | None


def _area(area) -> dict | None:
    return {"code": area.code, "name": area.name} if area else None


@router.get("/reference/reverse", response=ReverseOut, operation_id="reverseGeocode")
def reverse(request, params: Query[ReverseIn]):
    """What a point is near and which country, state and US county it is in, from the server's
    own boundaries and gazetteer: the point never leaves the server (D-20). 429 with
    Retry-After past 60 lookups a minute."""
    if not policy.is_family(request.user):
        raise HttpError(403, "not allowed")
    ratelimit.enforce("reverse-geocode", str(request.user.pk), REVERSE_RATE)
    found = reverse_geocode(params.lon, params.lat)
    near = found.place
    return {
        "label": found.label,
        "country": _area(found.country),
        "region": _area(found.region),
        "county": _area(found.county),
        "place": None
        if near is None
        else {
            "id": near.geonameid,
            "name": near.name,
            "admin1": near.admin1_name,
            "country_code": near.country_code,
            "country": near.country_name,
            "distance_m": round(near.distance_m, 1),
        },
    }


# --- Airlines (flight legs; OpenFlights reference data, no RLS) -------------------------------


class AirlineOut(Schema):
    id: int
    name: str
    iata: str
    icao: str
    country: str
    active: bool


class AirlineSearchIn(Schema):
    q: str = Field(min_length=2, max_length=64, description="IATA/ICAO code or name")
    limit: int = Field(20, ge=1, le=50)


@router.get("/reference/airlines", response=list[AirlineOut], operation_id="searchAirlines")
def search_airlines(request, params: Query[AirlineSearchIn]):
    """Airlines by code (IATA or ICAO: exact) or name/alias (contains). Exact code matches
    first, then active airlines, then by name; defunct airlines stay findable for old flights."""
    if not policy.is_family(request.user):
        raise HttpError(403, "not allowed")
    term = params.q.strip()
    code = term.upper()
    exact = Q(iata=code) | Q(icao=code)
    rows = (
        Airline.objects.filter(exact | Q(name__icontains=term) | Q(alias__icontains=term))
        .annotate(
            exact_rank=Case(
                When(exact, then=Value(0)), default=Value(1), output_field=IntegerField()
            )
        )
        .order_by("exact_rank", "-active", "name", "pk")[: params.limit]
    )
    return [
        {f: getattr(a, f) for f in ("id", "name", "iata", "icao", "country", "active")}
        for a in rows
    ]


# --- The self-hosted basemap (item 46c, D-480) -----------------------------------------------


class BasemapArchiveOut(Schema):
    name: str
    minzoom: int
    maxzoom: int
    bounds: list[float] = Field(description="west, south, east, north in degrees")
    bytes: int


class BasemapOut(Schema):
    enabled: bool = Field(
        description="true when TRAVEL_BASEMAP is on and an archive and the assets are installed"
    )
    base: str = Field(description="path prefix of the archives, glyphs and sprites (same origin)")
    fallback: str = Field(description='"hosted": OpenFreeMap outside the extract; "none": never')
    build: str = Field(description="the Protomaps build the archives were cut from, or empty")
    region: BasemapArchiveOut | None
    world: BasemapArchiveOut | None


@router.get("/reference/basemap", response=BasemapOut, operation_id="getBasemap")
def get_basemap(request):
    """Which self-hosted basemap files the map can use (docs/basemap.md). `enabled: false`
    means the map uses the hosted basemap, as it always did."""
    if not policy.is_family(request.user):
        raise HttpError(403, "not allowed")
    return basemap.info()
