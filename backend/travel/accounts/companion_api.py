"""What the companion app asks about itself (work-order item 44b, D-390; matrix §6.3 "Upload
tokens"). Upload token only: a browser session or any other bearer gets 401 here.

    GET /api/v1/companion/session   any live token: its prefix, name, scopes, the photo limits
                                    and, with `imports`, the import limits (the pairing check,
                                    and what the app needs to know before sending a file)
    GET /api/v1/companion/trips     a token with `trips_read`: the trip picker, id, title and
                                    dates of the confirmed trips its account may add photos to,
                                    in progress and nearest first, at most 50

Row-level security says the same: the token's context reads the trips only through the view
`trips_companiontrip` (trips migration 0016), which is empty without the scope.
"""

import datetime as dt

from django.conf import settings
from ninja import Router, Schema
from ninja.errors import HttpError

from travel.accounts.models import UploadToken
from travel.core import policy
from travel.core.api_auth import UploadTokenAuth
from travel.history.uploads import TOKEN_KINDS
from travel.media.processing import ACCEPTED_FORMATS
from travel.trips import companion

router = Router(tags=["companion"], auth=[UploadTokenAuth()])


class PhotoLimitsOut(Schema):
    max_bytes: int  # one photo (413 at start above it)
    chunk_bytes: int  # every chunk but the last
    max_pixels: int  # larger images fail in the worker
    formats: list[str]


class ImportLimitsOut(Schema):
    max_bytes: int  # one file (413 at start above it; the account's quota applies too)
    chunk_bytes: int  # every chunk but the last
    kinds: list[str]  # what the token may upload (`kind` of POST /uploads)


class CompanionSessionOut(Schema):
    token_prefix: str
    name: str
    scopes: list[str]
    photo_limits: PhotoLimitsOut
    # Only with the `imports` scope (D-430), else null.
    import_limits: ImportLimitsOut | None


class CompanionTripOut(Schema):
    id: int
    title: str
    start_date: dt.date
    end_date: dt.date


@router.get("/companion/session", response=CompanionSessionOut, operation_id="getCompanionSession")
def companion_session(request):
    """The token's own pairing: answers 200 while it is live, 401 once it is revoked or its
    account may no longer upload."""
    token = request.upload_token
    return {
        "token_prefix": token.token_prefix,
        "name": token.name,
        "scopes": list(token.scopes),
        "photo_limits": {
            "max_bytes": settings.TRAVEL_PHOTO_MAX_BYTES,
            "chunk_bytes": settings.TRAVEL_UPLOAD_CHUNK_BYTES,
            "max_pixels": settings.TRAVEL_PHOTO_MAX_PIXELS,
            "formats": [name.lower() for name in ACCEPTED_FORMATS],
        },
        "import_limits": (
            {
                "max_bytes": settings.TRAVEL_UPLOAD_MAX_BYTES,
                "chunk_bytes": settings.TRAVEL_UPLOAD_CHUNK_BYTES,
                "kinds": sorted(TOKEN_KINDS),
            }
            if token.has_scope(UploadToken.Scope.IMPORTS)
            else None
        ),
    }


@router.get("/companion/trips", response=list[CompanionTripOut], operation_id="listCompanionTrips")
def companion_trips(request):
    """Trips to offer in the companion's picker. A token paired before the trip list existed
    has no `trips_read` scope (403): add the device again on /devices."""
    if not policy.can_list_trips_with_token(request.user, request.upload_token):
        raise HttpError(403, "this device's pairing can't read the trip list; pair it again")
    return companion.picker_trips()
