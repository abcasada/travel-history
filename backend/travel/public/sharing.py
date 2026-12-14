"""Public sharing of one trip and one's public profile (permissions.md §6.5, §6.6; item 38,
D-420): the rules the API applies before the snapshot builder takes over.

Every decision is a `travel.core.policy` function and again in PostgreSQL: only the trip's owner
(an Admin or Member) makes it public, describes it or changes its link (`app.public_guard_trip`);
the owner, whatever their role, takes it down (`app.public_unshare`); the preview and status come
from `app.public_preview` / `app.public_status`, which refuse anyone but the trip's core editors
and its owner.
"""

from __future__ import annotations

import re
from typing import Any

from django.conf import settings
from django.db import DatabaseError, IntegrityError, transaction
from django.utils import timezone

from travel.accounts.models import PublicProfile
from travel.core import policy
from travel.core.choices import Visibility
from travel.media.models import Media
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
        "can_withdraw": policy.can_unshare_trip(user, trip),
        "path": f"/t/{trip.public_slug}" if mode != "off" else None,
        "profile_path": _profile_path(user, trip),
        "description": trip.public_description,
        "show_times": trip.public_show_times,
        "published_at": state.get("published_at"),
        "pending": bool(state.get("pending")),
        "failed": bool(state.get("failed")),
        "radius_m": settings.TRAVEL_PRIVACY_ZONE_RADIUS_M,
        "unprotected_homes": int(state.get("unprotected_homes") or 0),
    }


def _unprotected(count: int) -> str:
    homes = "1 home" if count == 1 else f"{count} homes"
    verb = "has" if count == 1 else "have"
    return (
        f"{homes} of people on this trip {verb} no map pin, so the page couldn't keep away from "
        "them: give every home a pin on the Homes page first"
    )


def set_sharing(
    user,
    trip: Trip,
    *,
    mode: str | None = None,
    description: str | None = None,
    show_times: bool | None = None,
    new_link: bool = False,
) -> Trip:
    """Change a trip's public sharing; the page is rebuilt (or withdrawn) before this returns.

    The owner who may no longer share (a Viewer now) may still turn it off, and only that
    (N-3, D-450). A link is new whenever sharing is turned on again or a listed trip becomes
    unlisted (N-5; `app.public_guard_trip` makes it)."""
    if not policy.can_share_trip(user, trip):
        only_off = (
            mode == "off" and description is None and show_times is None and not new_link
        )
        if only_off and policy.can_unshare_trip(user, trip):
            with guarded_write():
                builder.unshare(trip.pk)
            trip.refresh_from_db(fields=["visibility", "public_mode", "updated_at"])
            return trip
        raise TripError(403, "only the trip's owner shares it")
    if mode is not None and mode not in MODES:
        raise TripError(422, "mode must be off, unlisted or listed")
    turning_on = mode in ("unlisted", "listed")
    if turning_on and not settings.TRAVEL_PUBLIC_SHARING:
        raise TripError(409, OFF_ON_SERVER)
    if turning_on and mode_of(trip) == "off":
        # A home without a pin makes no privacy zone; the builder wouldn't publish anyway
        # (S-2, D-450), so say why now rather than leave a page that never appears.
        unprotected = int((builder.status(trip.pk) or {}).get("unprotected_homes") or 0)
        if unprotected:
            raise TripError(409, _unprotected(unprotected))
    if description is not None:
        if len(description) > DESCRIPTION_MAX:
            raise TripError(422, f"the description is longer than {DESCRIPTION_MAX} characters")
        trip.public_description = description
    if show_times is not None:
        trip.public_show_times = show_times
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
                "public_show_times",
                "public_slug",
                "updated_at",
            ]
        )
        builder.rebuild(trip.pk)
    # The database may have made a new link (turned on again, or no longer listed).
    trip.refresh_from_db(fields=["public_slug"])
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

BIO_MAX = 1000


def profile_out(user) -> dict[str, Any]:
    profile = own_profile(user)
    if profile is None:
        return {
            "enabled": False,
            "slug": "",
            "display_name": "",
            "bio": "",
            "avatar_media_id": None,
            "allow_indexing": False,
            "indexing_allowed_at": None,
            "path": None,
        }
    return {
        "enabled": profile.enabled,
        "slug": profile.slug,
        "display_name": profile.display_name,
        "bio": profile.bio,
        "avatar_media_id": profile.avatar_id,
        "allow_indexing": profile.allow_indexing,
        "indexing_allowed_at": profile.indexing_allowed_at,
        "path": f"/u/{profile.slug}" if profile.enabled else None,
    }


def _avatar(user, media_id: int | None) -> Media | None:
    if media_id is None:
        return None
    # Looked up under the caller's RLS: a photo they can't see is no photo at all.
    media = Media.objects.filter(pk=media_id).first()
    if media is None or not policy.can_use_as_avatar(user, media):
        raise TripError(422, "the profile picture must be one of your own photos")
    return media


def set_profile(
    user,
    *,
    enabled: bool,
    slug: str,
    display_name: str,
    bio: str = "",
    avatar_media_id: int | None = None,
    allow_indexing: bool = False,
) -> dict[str, Any]:
    if not policy.can_manage_public_profile(user):
        raise TripError(403, "not allowed")
    slug = slug.strip().lower()
    display_name = display_name.strip()
    bio = bio.strip()
    if enabled or slug:
        if not PROFILE_SLUG.match(slug) or slug in RESERVED_PROFILE_SLUGS:
            raise TripError(422, "the address takes 3 to 40 lower-case letters, digits and hyphens")
    if enabled and not display_name:
        raise TripError(422, "a public profile needs a name")
    if len(bio) > BIO_MAX:
        raise TripError(422, f"the bio is longer than {BIO_MAX} characters")
    if enabled and not settings.TRAVEL_PUBLIC_SHARING:
        raise TripError(409, OFF_ON_SERVER)
    avatar = _avatar(user, avatar_media_id)
    profile = own_profile(user) or PublicProfile(user_id=user.pk)
    profile.enabled = enabled
    profile.slug = slug or profile.slug
    profile.display_name = display_name
    profile.bio = bio
    profile.avatar = avatar
    if allow_indexing and not profile.allow_indexing:
        profile.indexing_allowed_at = timezone.now()  # when the owner opted in (D-440)
    elif not allow_indexing:
        profile.indexing_allowed_at = None
    profile.allow_indexing = allow_indexing
    try:
        with transaction.atomic():
            if not profile.slug:
                # Never enabled and no address yet: nothing to store.
                return profile_out(user)
            profile.save()
    except IntegrityError:
        raise TripError(409, "that address is taken") from None
    except DatabaseError as error:
        if getattr(error.__cause__, "sqlstate", "") == "42501":
            raise TripError(422, "the profile picture must be one of your own photos") from None
        raise
    return profile_out(user)
