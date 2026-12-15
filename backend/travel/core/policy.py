"""App-level permission rules (PLAN.md §6). The single place views/API consult before acting.

PostgreSQL row-level security enforces the same rules independently (core migration 0002); the
permission-matrix tests assert that both layers agree. Functions take the acting user (possibly
anonymous) and model instances. They run inside the request's RLS context, so lookups only see
rows the user may see - which is consistent with the rules, never more permissive.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

from django.db.models import Exists, OuterRef, Q, QuerySet

from travel.accounts.models import Person, Role
from travel.core.choices import Visibility

if TYPE_CHECKING:
    from travel.accounts.models import DeviceToken, UploadToken, User
    from travel.history.models import HomePeriod
    from travel.trips.models import Leg, Place, Purpose, Tag, Trip
    from travel.vehicles.models import Vehicle


# --- Who is acting -------------------------------------------------------------------------


def is_family(user) -> bool:
    return bool(user and user.is_authenticated and user.is_active)


def is_admin(user) -> bool:
    return is_family(user) and user.role == Role.ADMIN


def can_create(user) -> bool:
    """Members and the Admin own data; Viewers are read-only (PLAN.md D-27)."""
    return is_family(user) and user.role in (Role.ADMIN, Role.MEMBER)


# --- Trips ---------------------------------------------------------------------------------


def can_propose_route(user) -> bool:
    """Ask the routing proxy for a proposal (routing.md §13.1). Proposals exist to be saved on a
    leg, so Viewers (read-only) can't; RLS on the per-user cache says the same."""
    return can_create(user)


def is_person_on_trip(trip: Trip, person_id: int | None) -> bool:
    """An effective participant (§6.2): trip-level, or added to any leg by an include override."""
    from travel.trips.models import LegParticipantOverride, TripParticipant

    if person_id is None:
        return False
    return (
        TripParticipant.objects.filter(trip_id=trip.pk, person_id=person_id).exists()
        or LegParticipantOverride.objects.filter(
            leg__trip_id=trip.pk, person_id=person_id, include=True
        ).exists()
    )


def is_trip_participant(user, trip: Trip, *, on_trip: bool | None = None) -> bool:
    """`on_trip`, when given, is `is_person_on_trip(trip, user.person_id)` already looked up
    for many trips at once (`participating_trip_ids`), so a list asks the same rules without a
    query per trip."""
    if not is_family(user):
        return False
    if on_trip is not None:
        return on_trip
    return is_person_on_trip(trip, user.person_id)


def participating_trip_ids(user, trip_ids) -> set[int]:
    """The trips among `trip_ids` the user's person is an effective participant of (§6.2):
    the batch form of `is_trip_participant`, for `trip_access` over a page of trips."""
    from travel.trips.models import LegParticipantOverride, TripParticipant

    if not is_family(user) or user.person_id is None:
        return set()
    ids = list(trip_ids)
    trip_level = TripParticipant.objects.filter(trip_id__in=ids, person_id=user.person_id)
    on_legs = LegParticipantOverride.objects.filter(
        leg__trip_id__in=ids, person_id=user.person_id, include=True
    )
    return set(trip_level.values_list("trip_id", flat=True)) | set(
        on_legs.values_list("leg__trip_id", flat=True)
    )


def can_view_trip(user, trip: Trip, *, on_trip: bool | None = None) -> bool:
    """§6.2 by visibility, except that a candidate (a guess made from its owner's history, not
    yet reviewed) is its owner's alone whatever its visibility (D-200; trips migration 0010)."""
    if not is_family(user):
        return False
    if trip.owner_id == user.pk:
        return True
    if trip.status != "confirmed":
        return False
    if trip.visibility in (Visibility.FAMILY, Visibility.PUBLIC):
        return True
    return trip.visibility == Visibility.PARTICIPANTS and is_trip_participant(
        user, trip, on_trip=on_trip
    )


def visible_trips(user) -> QuerySet[Trip]:
    """Queryset form of can_view_trip (the API's starting point for any trip listing)."""
    from travel.trips.models import LegParticipantOverride, Trip, TripParticipant

    if not is_family(user):
        return Trip.objects.none()
    participates = Q()
    if user.person_id is not None:
        participates = Exists(
            TripParticipant.objects.filter(trip=OuterRef("pk"), person_id=user.person_id)
        ) | Exists(
            LegParticipantOverride.objects.filter(
                leg__trip=OuterRef("pk"), person_id=user.person_id, include=True
            )
        )
    shared = Q(visibility__in=[Visibility.FAMILY, Visibility.PUBLIC])
    if user.person_id is not None:
        shared |= Q(visibility=Visibility.PARTICIPANTS) & participates
    return Trip.objects.filter(Q(owner_id=user.pk) | (Q(status="confirmed") & shared))


def can_edit_trip_core(user, trip: Trip, *, on_trip: bool | None = None) -> bool:
    """Owner, or the Admin on any trip the Admin can see. Viewers are read-only even on a trip
    they own (one they made as a Member before becoming a Viewer: it stays as it is until they
    are a Member again or it is transferred; D-27, D-300; `app.can_edit_trip_core` agrees)."""
    if not can_create(user):
        return False
    return trip.owner_id == user.pk or (
        is_admin(user) and can_view_trip(user, trip, on_trip=on_trip)
    )


def can_set_trip_visibility(user, trip: Trip, visibility: str) -> bool:
    """The owner chooses freely. The Admin edits only trips they can see, so they cannot
    make one invisible to themselves (row-level security checks the updated row against the
    read policy too)."""
    if not can_edit_trip_core(user, trip):
        return False
    if trip.owner_id == user.pk or visibility in (Visibility.FAMILY, Visibility.PUBLIC):
        return True
    return visibility == Visibility.PARTICIPANTS and is_trip_participant(user, trip)


def can_view_trip_sharing(user, trip: Trip) -> bool:
    """Public mode, unlisted-link slug, publication status and the public page's preview: the
    trip's core editors, and its owner whatever their role, who may always take the page down
    (§6.3; `app.public_preview` and `app.public_status` agree; D-450). The slug is a
    capability URL, so nobody else needs it (trips API, D-81)."""
    return can_edit_trip_core(user, trip) or can_unshare_trip(user, trip)


def can_share_trip(user, trip: Trip) -> bool:
    """Share a confirmed trip publicly (an unlisted link, or listed on the owner's profile),
    change how, describe it, give it a new link, pick its public photos, or stop sharing it: the
    trip's owner only, while an Admin or Member (item 38, D-420; `app.public_guard_trip` and
    `app.set_public_photos` agree in SQL). The Admin edits others' trips but never publishes
    them; making a public trip non-public through its visibility stays a core edit."""
    return can_create(user) and trip.owner_id == user.pk and trip.status == "confirmed"


def can_unshare_trip(user, trip: Trip) -> bool:
    """Take one's own trip's public page down (only that): its owner, whatever their role, so a
    Member who became a Viewer isn't left with a page only the Admin can withdraw (delta review
    2026-12-14 N-3, D-450; `app.public_unshare` agrees in SQL)."""
    return is_family(user) and trip.owner_id == user.pk


def can_manage_public_profile(user) -> bool:
    """One's own public profile (the page listing one's listed trips): every active account,
    Viewers too (§6.3 "Public profile": own); the row is own-only under RLS (core 0002)."""
    return is_family(user)


def can_use_as_avatar(user, media) -> bool:
    """A public profile's picture: one of the user's own uploaded photos, already processed
    (its stripped thumbnail re-encode is what is published, D-220; item 39, D-440).
    `app.public_guard_profile_avatar` agrees in SQL."""
    return (
        can_manage_public_profile(user)
        and media.author_id == user.pk
        and media.source == "local"
        and bool(media.thumb_path)
    )


def can_set_trip_purpose(user, trip: Trip, purpose: Purpose) -> bool:
    """Purposes are per user: a trip takes only its owner's (so another user's purpose names
    never surface on a trip). For a new trip, pass an unsaved Trip owned by the creator."""
    return can_edit_trip_core(user, trip) and purpose.owner_id == trip.owner_id


def can_set_trip_cover(user, trip: Trip) -> bool:
    """Choose the cover among the trip's photos, or clear it: a core edit (D-220)."""
    return can_edit_trip_core(user, trip)


def can_delete_trip(user, trip: Trip) -> bool:
    """The owner only (PLAN.md D-17), and not while a Viewer (D-300)."""
    return can_create(user) and trip.owner_id == user.pk


def can_add_participant(user, trip: Trip, person: Person) -> bool:
    """Core editors add people they can see; adding someone can share the trip with them."""
    return can_edit_trip_core(user, trip) and can_view_person(user, person)


def can_remove_participant(user, trip: Trip) -> bool:
    return can_edit_trip_core(user, trip)


def can_set_participant_consent(user, trip: Trip, person: Person) -> bool:
    """A participant's public consent: their managing user decides (D-21, Q-7), Viewers
    included - it is a privacy choice about themselves, not a contribution."""
    return can_view_trip(user, trip) and can_set_public_consent(user, person)


def can_contribute(user, trip: Trip, *, on_trip: bool | None = None) -> bool:
    """Notes, photos, own legs, own tags, own GPS track: the owner or a participant (Members and
    the Admin only)."""
    if not can_create(user) or not can_view_trip(user, trip, on_trip=on_trip):
        return False
    return trip.owner_id == user.pk or is_trip_participant(user, trip, on_trip=on_trip)


def can_edit_contribution(user, obj) -> bool:
    """Notes, photos, own tags on a trip, GPS tracks: their author, while they may still
    contribute to the trip - the same rule as a contributed leg (D-81, D-89)."""
    return is_family(user) and obj.author_id == user.pk and can_contribute(user, obj.trip)


def author_left_trip(trip: Trip, author_id: int) -> bool:
    """The author of a contribution is no longer on the trip: not its owner, and their person
    (if any) is no longer an effective participant (Q-16)."""
    from travel.accounts.models import UserDirectory

    if author_id == trip.owner_id:
        return False
    person_id = UserDirectory.objects.filter(pk=author_id).values_list("person_id", flat=True)
    return not is_person_on_trip(trip, person_id.first())


def can_delete_left_contribution(user, trip: Trip, author_id: int) -> bool:
    """Q-16 (Adam, 2026-11-17): the trip owner may delete what a removed participant left on
    the trip (legs, notes, tracks, tags, photos), so nothing is left that nobody may delete."""
    return (
        can_create(user)
        and trip.owner_id == user.pk
        and author_id != user.pk
        and author_left_trip(trip, author_id)
    )


def can_delete_contribution(user, obj) -> bool:
    """Its author while they may contribute; afterwards the trip owner (Q-16)."""
    if not is_family(user):
        return False
    return can_edit_contribution(user, obj) or can_delete_left_contribution(
        user, obj.trip, obj.author_id
    )


def new_leg_kind(user, trip: Trip, *, on_trip: bool | None = None) -> str | None:
    """What a new leg by this user becomes: core editors add core legs; other contributors add
    their own legs (`is_contribution`, participant_scope author, D-22); anyone else: None."""
    if can_edit_trip_core(user, trip, on_trip=on_trip):
        return "core"
    if can_contribute(user, trip, on_trip=on_trip):
        return "contribution"
    return None


def can_edit_leg(user, leg: Leg) -> bool:
    if leg.is_contribution:
        return leg.author_id == user.pk and can_contribute(user, leg.trip)
    return can_edit_trip_core(user, leg.trip)


def can_save_route_version(user, leg: Leg) -> bool:
    """A new frozen route version (rule 5) is an edit of the leg: same people (RLS route_insert
    checks `app.can_edit_leg`)."""
    return is_family(user) and can_edit_leg(user, leg)


def leg_points_owner_id(leg: Leg) -> int:
    """Whose raw history describes this leg: the author of a contributed leg, else the trip
    owner (SQL: `app.leg_points_owner`)."""
    return leg.author_id if leg.is_contribution else leg.trip.owner_id


def can_request_map_match(user, leg: Leg) -> bool:
    """Matching a leg to roads (routing.md §13.3, D-270) reads its points owner's raw history
    and saves a new route version: only that owner, while they may edit the leg (RLS
    `trips_mapmatch` own_all, `route_insert`)."""
    return can_save_route_version(user, leg) and user.pk == leg_points_owner_id(leg)


def can_delete_leg(user, leg: Leg) -> bool:
    """As editing (a contributor's leg by its author while they may still contribute; core
    legs by core editors), plus the trip owner for a leg whose author left the trip (Q-16)."""
    if not is_family(user):
        return False
    if can_edit_leg(user, leg):
        return True
    return leg.is_contribution and can_delete_left_contribution(user, leg.trip, leg.author_id)


def can_reorder_legs(user, trip: Trip) -> bool:
    """The order of all legs, contributed ones included, is part of the trip's core."""
    return can_edit_trip_core(user, trip)


def can_edit_stops(user, trip: Trip) -> bool:
    """Stops (lodging, destinations) are the trip's core itinerary (§6.4)."""
    return can_edit_trip_core(user, trip)


def can_use_place(user, trip: Trip, place: Place) -> bool:
    """A stop's place: one the user owns, or one already on the same trip. A place can be a
    home address, so a guessed id must not move it onto a trip others can read."""
    from travel.trips.models import Stop

    if not is_family(user) or not can_view_trip(user, trip):
        return False
    return place.owner_id == user.pk or Stop.objects.filter(trip_id=trip.pk, place=place).exists()


def can_tag_trip(user, trip: Trip, tag: Tag) -> bool:
    """Own tags only: tag definitions are per user (§6.3, 'Tags (definitions): own')."""
    return can_contribute(user, trip) and tag.owner_id == user.pk


def can_create_tag(user) -> bool:
    """Tag definitions are per user; Viewers are read-only and have none to add."""
    return can_create(user)


def can_edit_tag(user, tag: Tag) -> bool:
    """Rename, recolor or delete a tag definition: its owner only. Deleting it takes it off
    every trip it is on (only the owner's own tags are ever on a trip under their name)."""
    return is_family(user) and tag.owner_id == user.pk


def can_create_purpose(user) -> bool:
    """Purposes are per user like tags; Viewers own no trips, so they have none to add."""
    return can_create(user)


def can_edit_purpose(user, purpose: Purpose) -> bool:
    """Rename, reorder, archive, or change the default visibility: its owner only. Viewers
    are read-only (and are seeded no purposes)."""
    return can_create(user) and purpose.owner_id == user.pk


def can_set_leg_participation(user, leg: Leg, person: Person) -> bool:
    """Core editors manage everyone's legs; participants set which legs they themselves were on.
    Either way only for people the user can see (a leg must not reveal a hidden person)."""
    if not can_view_person(user, person):
        return False
    if can_edit_trip_core(user, leg.trip):
        return True
    return manages_person(user, person) and can_contribute(user, leg.trip)


def can_set_own_leg_participation(user, trip: Trip, *, on_trip: bool | None = None) -> bool:
    """ "I was on this leg" (`PUT /legs/{id}/my-participation`) on any of the trip's legs:
    `can_set_leg_participation` for the caller's own person, who is always visible to them and
    managed by them. Without a person there is nobody to put on a leg."""
    if not is_family(user) or user.person_id is None:
        return False
    return can_edit_trip_core(user, trip, on_trip=on_trip) or can_contribute(
        user, trip, on_trip=on_trip
    )


def can_set_public_consent(user, person: Person) -> bool:
    return manages_person(user, person)


# Duplicate trips (item 34, D-320). Merging folds one trip of an owner into another of the same
# owner; joining moves the caller's own trip into someone else's trip they are on, as their
# contributions. Candidates are merged in the review queue instead (`can_review_candidate`).
# SQL: `app.can_merge_trips`, `app.can_join_trip` (trips 0014).


def can_check_duplicates(user) -> bool:
    """The duplicate offers and their dismissals: only people who could act on them."""
    return can_create(user)


def can_merge_trip(user, trip: Trip, *, on_trip: bool | None = None) -> bool:
    """This trip may take part in a merge by the caller: a confirmed trip whose core they may
    edit (its owner, or the Admin on a trip they see; never a Viewer)."""
    return trip.status == "confirmed" and can_edit_trip_core(user, trip, on_trip=on_trip)


def can_merge_trips(user, survivor: Trip, other: Trip) -> bool:
    """Two trips of the same owner, both of which the caller may edit (matrix row "Merge
    duplicate trips": the Admin if they can edit both; a Member who owns them). Never two
    owners' trips: that would take a trip from its owner without their say (D-17)."""
    return (
        survivor.pk != other.pk
        and survivor.owner_id == other.owner_id
        and can_merge_trip(user, survivor)
        and can_merge_trip(user, other)
    )


def can_join_into(user, trip: Trip, *, on_trip: bool | None = None) -> bool:
    """One of the caller's own trips may be joined into this one: someone else's confirmed trip
    the caller may contribute to (they are on it)."""
    return (
        trip.status == "confirmed"
        and trip.owner_id != user.pk
        and can_contribute(user, trip, on_trip=on_trip)
    )


def can_join_trip(user, survivor: Trip, other: Trip) -> bool:
    """Move `other`, the caller's own trip, into `survivor` as their contributions ("join
    existing trip"). Only the owner gives up their trip; nothing goes onto a public trip from a
    trip that wasn't public (D-109)."""
    return (
        survivor.pk != other.pk
        and other.status == "confirmed"
        and can_delete_trip(user, other)
        and can_join_into(user, survivor)
        and (survivor.visibility != Visibility.PUBLIC or other.visibility == Visibility.PUBLIC)
    )


def can_offer_trip(user, trip: Trip) -> bool:
    """Offer one's own confirmed trip to another account (item 35, D-360). Viewers too: a
    Viewer-owner's trips are frozen (D-300) and handing them on is the only thing left to do
    with them. Never someone else's trip, not even by the Admin (D-17: nobody takes a trip from
    its owner; `app.offer_transfers` agrees)."""
    return is_family(user) and trip.owner_id == user.pk and trip.status == "confirmed"


def can_reassign_trip(user, trip: Trip, *, on_trip: bool | None = None) -> bool:
    """Change a trip's owner directly, without an offer (item 47, D-500, Adam's request): the
    Admin, on a confirmed trip they can see, as for core edits (vis). Everyone else hands trips
    on by offer (`can_offer_trip`). `app.can_reassign_trip` and `app.reassign_trips` agree."""
    return (
        is_admin(user)
        and trip.status == "confirmed"
        and can_view_trip(user, trip, on_trip=on_trip)
    )


def can_own_trips(target: User) -> bool:
    """Who may be given trips: an active Admin or Member (a Viewer's trips are frozen, D-300;
    `app.can_own_trips`)."""
    return bool(target.is_active and target.role in (Role.ADMIN, Role.MEMBER))


def can_reassign_trip_to(user, trip: Trip, target: User) -> bool:
    return can_reassign_trip(user, trip) and can_own_trips(target)


def can_offer_vehicle(user, vehicle: Vehicle) -> bool:
    """Offer a vehicle: its managing user only (not the Admin managing it as Admin), and not one
    merged into another."""
    return (
        is_family(user)
        and vehicle.merged_into_id is None
        and vehicle_manager_id(vehicle) == user.pk
    )


def can_receive_transfers(user) -> bool:
    """Admins and Members receive trips and vehicles; a Viewer would own a frozen trip."""
    return can_create(user)


def can_view_transfer_offer(user, offer) -> bool:
    """An offer is its offerer's and its recipient's (`transfer_select`)."""
    return is_family(user) and user.pk in (offer.from_user_id, offer.to_user_id)


def can_decide_transfer_offer(user, offer) -> bool:
    """Accept: the recipient, while an Admin or Member (`app.accept_transfer_offers`)."""
    return can_receive_transfers(user) and offer.to_user_id == user.pk


def can_decline_transfer_offer(user, offer) -> bool:
    return is_family(user) and offer.to_user_id == user.pk


def can_withdraw_transfer_offer(user, offer) -> bool:
    return is_family(user) and offer.from_user_id == user.pk


def trip_access(user, trip: Trip, *, on_trip: bool | None = None) -> dict:
    """What the caller may do with one trip, for the UI to show exactly those controls (item 33,
    D-300): every flag is one of the rules above, so the client never re-implements them and the
    two can't drift. `read_only` says why `contribute` is false ("viewer": Viewers add nothing;
    "not_on_trip": only the owner and the people on the trip add to it), so a page can explain
    instead of offering a control the server would refuse. Pass `on_trip` from
    `participating_trip_ids` when building it for many trips."""
    edit = can_edit_trip_core(user, trip, on_trip=on_trip)
    contribute = can_contribute(user, trip, on_trip=on_trip)
    read_only = None
    if not contribute:
        read_only = "viewer" if not can_create(user) else "not_on_trip"
    return {
        "edit": edit,
        "delete": can_delete_trip(user, trip),
        "contribute": contribute,
        "add_leg": new_leg_kind(user, trip, on_trip=on_trip),
        "edit_people": edit and can_remove_participant(user, trip),
        "edit_stops": edit and can_edit_stops(user, trip),
        "reorder_legs": edit and can_reorder_legs(user, trip),
        "set_cover": edit and can_set_trip_cover(user, trip),
        "set_my_legs": can_set_own_leg_participation(user, trip, on_trip=on_trip),
        "review_flags": can_resolve_review_flag(user, trip),
        "merge": can_merge_trip(user, trip, on_trip=on_trip),
        "join": can_join_into(user, trip, on_trip=on_trip),
        "transfer": can_offer_trip(user, trip),
        "reassign": can_reassign_trip(user, trip, on_trip=on_trip),
        "share": can_share_trip(user, trip),
        "read_only": read_only,
    }


# --- Accounts and people -------------------------------------------------------------------


def can_view_account(user, target: User) -> bool:
    """The full account row - email, OIDC issuer and subject, role: the account itself and the
    Admin only (D-72). Deactivated accounts see nothing, not even themselves (D-53)."""
    return is_family(user) and (target.pk == user.pk or is_admin(user))


def can_view_directory(user) -> bool:
    """Display names (and person link, active flag) of every account: the whole family (D-76)."""
    return is_family(user)


def can_view_person(user, person: Person) -> bool:
    """Mirror of app.can_view_person: family-visible people, people I created, my own person,
    anyone on a trip I can see (trip-level or a leg override), owners of vehicles I can see."""
    from travel.trips.models import LegParticipantOverride, TripParticipant
    from travel.vehicles.models import VehicleOwnership

    if not is_family(user):
        return False
    if (
        person.visibility == Person.Visibility.FAMILY
        or person.created_by_id == user.pk
        or person.pk == user.person_id
    ):
        return True
    trips = visible_trips(user)
    if TripParticipant.objects.filter(person_id=person.pk, trip__in=trips).exists():
        return True
    if LegParticipantOverride.objects.filter(person_id=person.pk, leg__trip__in=trips).exists():
        return True
    owned = VehicleOwnership.objects.filter(owner_person_id=person.pk).select_related("vehicle")
    return any(can_view_vehicle(user, o.vehicle) for o in owned)


def can_create_person(user) -> bool:
    """Any Member or the Admin adds people (travellers without accounts, e.g. children);
    Viewers are read-only (§6.3 'Person: create')."""
    return can_create(user)


def can_create_own_person(user) -> bool:
    """Create a person and link one's own account to it, once: how an account becomes a
    traveller who can be put on trips. Linking to an existing person stays an Admin task
    (the SQL guard allows it only for a person the user manages)."""
    return can_create_person(user) and user.person_id is None


def can_edit_person(user, person: Person) -> bool:
    """Rename a person or change their visibility (§6.3 'Person: edit'): the managing user or
    the Admin, for a person they can see. Viewers are read-only, even for their own person
    (D-113; app.person_update agrees)."""
    if not can_create(user) or not can_view_person(user, person):
        return False
    return is_admin(user) or manages_person(user, person)


def manages_person(user, person: Person) -> bool:
    """The linked account if the person has one, else whoever created the person."""
    from travel.accounts.models import UserDirectory

    if not is_family(user):
        return False
    linked = UserDirectory.objects.filter(person_id=person.pk).values_list("pk", flat=True).first()
    if linked is not None:
        return linked == user.pk
    return person.created_by_id == user.pk


# --- Vehicles ------------------------------------------------------------------------------


def vehicle_manager_id(vehicle: Vehicle, on: dt.date | None = None) -> int | None:
    """Current owner's account if the owner person has one, else the record's creator."""
    from travel.accounts.models import UserDirectory

    on = on or dt.date.today()
    current = vehicle.ownerships.filter(
        Q(valid_from__isnull=True) | Q(valid_from__lte=on),
        Q(valid_to__isnull=True) | Q(valid_to__gt=on),
        owner_person__isnull=False,
    ).values_list("owner_person_id", flat=True)
    for person_id in current:
        account = UserDirectory.objects.filter(person_id=person_id, is_active=True).values_list(
            "pk", flat=True
        )
        if account:
            return account[0]
    return vehicle.created_by_id


def can_view_vehicle(user, vehicle: Vehicle) -> bool:
    if not is_family(user):
        return False
    return (
        not vehicle.hidden
        or vehicle.created_by_id == user.pk
        or vehicle_manager_id(vehicle) == user.pk
    )


def can_manage_vehicle(user, vehicle: Vehicle) -> bool:
    if not is_family(user):
        return False
    return vehicle_manager_id(vehicle) == user.pk or (
        is_admin(user) and can_view_vehicle(user, vehicle)
    )


def can_use_vehicle(user, vehicle: Vehicle) -> bool:
    """Put a vehicle on a leg: any vehicle the user can see (a hidden one only by its manager)."""
    return can_create(user) and can_view_vehicle(user, vehicle)


def can_view_vehicle_private(user, vehicle: Vehicle) -> bool:
    """Plate and VIN: the managing user only (not even the Admin)."""
    return is_family(user) and vehicle_manager_id(vehicle) == user.pk


def can_create_vehicle(user) -> bool:
    return can_create(user)


def can_merge_vehicles(user, source: Vehicle, target: Vehicle) -> bool:
    """Both vehicles must be the caller's to manage (SQL: `app.merge_vehicle`)."""
    return (
        can_create(user)
        and can_view_vehicle(user, source)
        and can_manage_vehicle(user, source)
        and can_view_vehicle(user, target)
        and can_manage_vehicle(user, target)
    )


def can_delete_vehicle(user, vehicle: Vehicle) -> bool:
    """The managing user (RLS `vehicle_delete`); only while unused (a trigger checks that)."""
    return is_family(user) and vehicle_manager_id(vehicle) == user.pk


def can_check_vehicle_plate(user, vehicle: Vehicle) -> bool:
    """ "Is it this one?": Admins and Members, against a vehicle they can see
    (SQL: `app.vehicle_plate_matches`, which answers only true or false)."""
    return can_create(user) and can_view_vehicle(user, vehicle)


# --- Raw history and homes -----------------------------------------------------------------


def can_access_raw_history(user, owner_id: int) -> bool:
    """Raw points, segments, imports, coverage: only their owner, never the Admin."""
    return is_family(user) and owner_id == user.pk


def can_import(user) -> bool:
    return can_create(user)


def can_import_with_token(user, token: UploadToken | None) -> bool:
    """Importing as `user`, with the companion's upload token or without one (item 43i, D-430).
    A browser or OIDC request has no token: the role decides. A token must be live and owned by
    `user`, hold the `imports` scope, and its owner must still be allowed to import."""
    if token is None:
        return can_import(user)
    return (
        can_use_upload_token(user, token)
        and token.has_scope(token.Scope.IMPORTS)
        and can_import(user)
    )


def can_commit_trip_sheet(user, batch) -> bool:
    """Preview, commit or discard a trip spreadsheet import (§28.10): only its owner, never the
    Admin (imports are raw history)."""
    return can_import(user) and batch.owner_id == user.pk


def can_reimport_trip(user, trip: Trip) -> bool:
    """A spreadsheet key stands only for the importer's own trip (§28.10): the importer never
    edits someone else's trip, even one the Admin could edit in the app."""
    return can_import(user) and trip.owner_id == user.pk


def can_group_flights(user) -> bool:
    """Turn one's own imported flight records into trips and candidates (§12.4)."""
    return can_import(user)


def can_review_candidate(user, trip: Trip) -> bool:
    """Confirm, split, merge or reject a trip candidate (§11, §12.4): its owner only.
    Candidates are guesses made from the owner's raw history, their owner's alone until
    confirmed (D-200), so not even the Admin reviews them."""
    return can_import(user) and trip.owner_id == user.pk and trip.status == "candidate"


def can_detect_trips(user) -> bool:
    """Run trip detection over one's own raw history (§11, D-200); Viewers have none."""
    return can_create(user) and can_access_raw_history(user, user.pk)


def can_resolve_review_flag(user, trip: Trip) -> bool:
    """See and resolve a trip's review flags ("its source changed", rule 7): the trip's owner,
    whose imports and history raised them (D-200)."""
    return can_import(user) and trip.owner_id == user.pk


def can_apply_sheet_version(user, trip: Trip) -> bool:
    """Apply a re-imported trip sheet's version to a flagged trip (item 43g, D-280): someone
    who may edit the trip's core fields *and* whose sheet it is. The sheet's parsed tabs and
    its link to the trip are their owner's raw history (own-only), and a key only ever stands
    for the importer's own trip (§28.10), so in practice this is the trip's owner; the Admin,
    who may edit others' trips, can't read their sheets."""
    return can_edit_trip_core(user, trip) and can_resolve_review_flag(user, trip)


# --- Device tokens and tracker ingestion (PLAN.md §9.1) ------------------------------------


def can_list_device_tokens(user) -> bool:
    """A user's own tokens (row-level security shows no one else's, not even to the Admin)."""
    return is_family(user)


def can_create_device_token(user) -> bool:
    """Tokens record raw history, which Viewers don't have."""
    return can_create(user)


def can_revoke_device_token(user, token: DeviceToken) -> bool:
    return can_create(user) and token.user_id == user.pk


def can_ingest_points(user, token: DeviceToken) -> bool:
    """A tracker request acting as the token's owner: points go only into that owner's
    history, only while the token is live and the owner may have raw history."""
    return can_create(user) and token.user_id == user.pk and token.revoked_at is None


# --- Companion upload tokens (D-290) --------------------------------------------------------


def can_list_upload_tokens(user) -> bool:
    """A user's own tokens (row-level security shows no one else's, not even to the Admin)."""
    return is_family(user)


def can_create_upload_token(user) -> bool:
    """The token adds photos to trips, which Viewers can't."""
    return can_create(user)


def can_revoke_upload_token(user, token: UploadToken) -> bool:
    return can_create(user) and token.user_id == user.pk


def can_use_upload_token(user, token: UploadToken) -> bool:
    """A companion request acting as the token's owner, while the token is live and the owner
    may still add photos anywhere."""
    return can_create(user) and token.user_id == user.pk and token.revoked_at is None


def token_has_scope(token: UploadToken, scope: str) -> bool:
    """The pairing's opt-in scopes (D-390, D-430): what `UploadTokenAuth(scope=…)` asks for."""
    return token.has_scope(scope)


def can_list_trips_with_token(user, token: UploadToken) -> bool:
    """The companion's trip picker (D-390): a live token given the `trips_read` scope. Which
    trips it lists is the database's view `trips_companiontrip` (confirmed trips the account may
    add photos to, `app.can_contribute`), which repeats this check."""
    from travel.accounts.models import UploadToken

    return can_use_upload_token(user, token) and UploadToken.Scope.TRIPS_READ in token.scopes


def can_add_photos_with_token(user, token: UploadToken, trip_id: int) -> bool:
    """Photos to this trip from the companion: the contribution rule (owner or participant), for
    a live photo-scope token. Asked of the database's own rule, `app.can_contribute`: the token's
    row-level-security context can't read the trip or participant tables the Python rule
    (`can_contribute`) looks at (trips 0017, D-410), and the SQL function is the rule RLS
    enforces anyway. By id: the token never holds the trip's row."""
    from django.db import connection

    from travel.accounts.models import UploadToken

    if not can_use_upload_token(user, token) or UploadToken.Scope.PHOTOS not in token.scopes:
        return False
    with connection.cursor() as cursor:
        cursor.execute("SELECT app.can_contribute(%s)", [trip_id])
        return bool(cursor.fetchone()[0])


def can_view_home_period(user, period: HomePeriod) -> bool:
    """Own (the managing user's), and family-shared ones read-only (§6.3)."""
    return is_family(user) and (period.managed_by_id == user.pk or period.shared_with_family)


def can_create_home_period(user, person: Person) -> bool:
    """Members and the Admin, for a person they manage (themselves, or someone they added who
    has no account); Viewers only read shared ones (§6.3, D-160)."""
    return can_create(user) and manages_person(user, person)


def can_edit_home_period(user, period: HomePeriod) -> bool:
    """Edit, confirm, reject or delete: only the managing user, never the Admin for someone
    else, and not a Viewer (D-160)."""
    return can_create(user) and period.managed_by_id == user.pk


def can_detect_home_periods(user) -> bool:
    """Suggestions come from the user's own raw history."""
    return can_create(user) and can_access_raw_history(user, user.pk)


# --- Administration ------------------------------------------------------------------------


def can_manage_access(user) -> bool:
    """Access requests, allowlist, invites (item 37), roles."""
    return is_admin(user)


def can_manage_push_subscriptions(user) -> bool:
    """Web Push on one's own browsers (auth.md §7.5, item 37): every active account, and only
    its own subscriptions (row-level security: core 0002 `own_all`)."""
    return is_family(user)


def can_link_account_to_person(user, target: User, person: Person) -> bool:
    """The onboarding's link to an existing person (auth.md §7.3, item 36): the Admin links a
    new account to a person they can see who has no account yet (the SQL guard lets only the
    Admin link someone else's account; the one-to-one link refuses a second account)."""
    from travel.accounts.models import UserDirectory

    return (
        is_admin(user)
        and target.person_id is None
        and can_view_person(user, person)
        and not UserDirectory.objects.filter(person_id=person.pk).exists()
    )


def can_change_role(user, target: User) -> bool:
    """The Admin changes other users' roles; not their own (no accidental lock-out)."""
    return is_admin(user) and target.pk != user.pk


def can_deactivate_account(user, target: User) -> bool:
    """In the app only the Admin (de)activates accounts, not their own (the database guard
    allows only the Admin; no endpoint does it yet). The server's `deactivate_account` runs as
    the owner role, outside the app roles (F-3, D-108)."""
    return is_admin(user) and target.pk != user.pk
