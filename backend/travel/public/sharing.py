"""Public sharing of one trip and one's public profile (permissions.md §6.5, §6.6; item 38,
D-420): the rules the API applies before the snapshot builder takes over.

Every decision is a `travel.core.policy` function and again in PostgreSQL: only the trip's owner
(an Admin or Member) makes it public (`app.public_guard_trip`); the preview and status come from
`app.public_preview` / `app.public_status`, which refuse anyone but the trip's core editors.
"""

from __future__ import annotations

import re
from typing import Any

from django.conf import settings
from django.db import DatabaseError, IntegrityError, transaction

from travel.accounts.models import PublicProfile
from travel.core import policy
from travel.core.choices import Visibility
from travel.trips.models import Trip, new_public_slug
from travel.trips.services import TripError, guarded_write

from . import builder

MODES = ("off", "unlisted", "listed")
# Turning sharing off leaves the trip with the family: the audience it had while public,
# minus anonymous visitors. Its owner can narrow it afterwards on the edit page.
VISIBILITY_WHEN_OFF = Visibility.FAMILY
DESCRIPTION_MAX = 4000

PROFILE_SLUG = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,38}[a-z0-9])$")
# Paths a profile can't take: they'd read like the site's own pages.
RESERVED_PROFILE_SLUGS = frozenset(
    {"admin", "api", "app", "auth", "invite", "login", "logout", "public", "static", "travel"}
)

OFF_ON_SERVER = "public sharing is turned off on this server"


def pages_on() -> bool:
    """Whether this server answers public pages at all (also the renderer's check): the switch
    is on, and the whole app is public (scope `all`, go-live) or the server is a DEBUG
    development server (whose public host names answer nothing, travel.core.exposure)."""
    return settings.TRAVEL_PUBLIC_SHARING and (
        settings.TRAVEL_PUBLIC_SCOPE == "all" or settings.DEBUG
    )


def mode_of(trip: Trip) -> str:
    return trip.public_mode if trip.visibility == Visibility.PUBLIC else "off"


def own_profile(user) -> PublicProfile | None:
    """The caller's own profile row (own-only under RLS)."""
    if not policy.is_family(user):
        return None
    return PublicProfile.objects.filter(user_id=user.pk).first()


def _profile_path(user, trip: Trip) -> str | None:
    if mode_of(trip) != Trip.PublicMode.LISTED or trip.owner_id != user.pk:
        return None
    profile = own_profile(user)
    if profile is None or not profile.enabled:
        return None
    return f"/u/{profile.slug}/{trip.public_slug}"


def sharing_out(user, trip: Trip) -> dict[str, Any]:
    """The trip page's sharing block (TripSharingOut); only for `can_view_trip_sharing`."""
    mode = mode_of(trip)
    state = builder.status(trip.pk) or {}
    return {
        "mode": mode,
        "available": settings.TRAVEL_PUBLIC_SHARING,
        "can_change": policy.can_share_trip(user, trip),
        "path": f"/t/{trip.public_slug}" if mode != "off" else None,
        "profile_path": _profile_path(user, trip),
        "description": trip.public_description,
        "published_at": state.get("published_at"),
        "pending": bool(state.get("pending")),
        "failed": bool(state.get("failed")),
        "radius_m": settings.TRAVEL_PRIVACY_ZONE_RADIUS_M,
    }


def set_sharing(
    user,
    trip: Trip,
    *,
    mode: str | None = None,
    description: str | None = None,
    new_link: bool = False,
) -> Trip:
    """Change a trip's public sharing; the page is rebuilt (or withdrawn) before this returns."""
    if not policy.can_share_trip(user, trip):
        raise TripError(403, "only the trip's owner shares it")
    if mode is not None and mode not in MODES:
        raise TripError(422, "mode must be off, unlisted or listed")
    turning_on = mode in ("unlisted", "listed")
    if turning_on and not settings.TRAVEL_PUBLIC_SHARING:
        raise TripError(409, OFF_ON_SERVER)
    if description is not None:
        if len(description) > DESCRIPTION_MAX:
            raise TripError(422, f"the description is longer than {DESCRIPTION_MAX} characters")
        trip.public_description = description
    if turning_on:
        trip.visibility = Visibility.PUBLIC
        trip.public_mode = mode
    elif mode == "off" and trip.visibility == Visibility.PUBLIC:
        trip.visibility = VISIBILITY_WHEN_OFF
        trip.public_mode = ""
    if new_link:
        trip.public_slug = new_public_slug()
    with guarded_write():
        trip.save(
            update_fields=[
                "visibility",
                "public_mode",
                "public_description",
                "public_slug",
                "updated_at",
            ]
        )
        builder.rebuild(trip.pk)
    return trip


def preview(user, trip: Trip) -> dict[str, Any]:
    if not policy.can_view_trip_sharing(user, trip):
        raise TripError(403, "only the trip's editors see its public page before it's shared")
    content = builder.preview(trip.pk)
    if content is None:
        raise TripError(409, "only confirmed trips can be shared")
    return content


def set_public_photos(user, trip: Trip, media_ids: list[int]) -> int:
    if not policy.can_share_trip(user, trip):
        raise TripError(403, "only the trip's owner picks its public photos")
    try:
        with transaction.atomic():
            return builder.set_public_photos(trip.pk, list(dict.fromkeys(media_ids)))
    except DatabaseError as error:
        if getattr(error.__cause__, "sqlstate", "") == "22023":
            raise TripError(422, "not a photo of this trip") from None
        raise


# --- Public profile --------------------------------------------------------------------------


def profile_out(user) -> dict[str, Any]:
    profile = own_profile(user)
    if profile is None:
        return {"enabled": False, "slug": "", "display_name": "", "path": None}
    return {
        "enabled": profile.enabled,
        "slug": profile.slug,
        "display_name": profile.display_name,
        "path": f"/u/{profile.slug}" if profile.enabled else None,
    }


def set_profile(user, *, enabled: bool, slug: str, display_name: str) -> dict[str, Any]:
    if not policy.can_manage_public_profile(user):
        raise TripError(403, "only Admins and Members have a public profile")
    slug = slug.strip().lower()
    display_name = display_name.strip()
    if enabled or slug:
        if not PROFILE_SLUG.match(slug) or slug in RESERVED_PROFILE_SLUGS:
            raise TripError(
                422, "the address takes 3 to 40 lower-case letters, digits and hyphens"
            )
    if enabled and not display_name:
        raise TripError(422, "a public profile needs a name")
    if enabled and not settings.TRAVEL_PUBLIC_SHARING:
        raise TripError(409, OFF_ON_SERVER)
    profile = own_profile(user) or PublicProfile(user_id=user.pk)
    profile.enabled = enabled
    profile.slug = slug or profile.slug
    profile.display_name = display_name
    try:
        with transaction.atomic():
            if not profile.slug:
                # Never enabled and no address yet: nothing to store.
                return profile_out(user)
            profile.save()
    except IntegrityError:
        raise TripError(409, "that address is taken") from None
    return profile_out(user)
