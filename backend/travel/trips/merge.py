"""Merging duplicate trips and joining someone else's trip (work-order item 34, T35, D-320).

- **Merge**: two confirmed trips of one owner become one. The survivor (by default the one made
  first, phases.md 8.3) keeps its id, title, purpose and sharing settings; everything on the
  other trip moves to it as it is, and the other trip is deleted.
- **Join** ("join existing trip"): the owner of a trip moves it into someone else's trip they
  are on. What they bring becomes their contributions there (legs, notes, photos, tags, tracks;
  their trip's notes become a note); the itinerary (stops), the people list and the sharing of
  the existing trip stay its owner's.

The preview runs as the caller under row-level security and says exactly what will move, what
stays behind and who will see what afterwards; the change itself is one SECURITY DEFINER
function (`app.merge_trips` / `app.join_trip`, trips migration 0014) that checks the same rule
as `travel.core.policy`, moves rows in place (ids kept, so route versions are untouched, rule 5)
and writes an audit row. Photo files are linked into the survivor's folder before the
transaction commits; the other trip's folder is deleted after it.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import zoneinfo
from collections import Counter
from typing import Any

from django.db import DatabaseError, connection, transaction

from travel.accounts.models import Person, UserDirectory
from travel.core import policy
from travel.core.choices import Visibility
from travel.media import store
from travel.media.models import Media
from travel.stats.tasks import request_refresh

from .models import (
    Leg,
    LegParticipantOverride,
    ReviewFlag,
    Route,
    Stop,
    TrackContribution,
    Trip,
    TripNote,
    TripParticipant,
    TripSheetLink,
    TripTag,
)
from .services import TripError, invalid

MERGE = "merge"
JOIN = "join"

# Every foreign key to a trip, and what a merge / a join does with the other trip's rows
# (tests/test_trip_merge.py compares this with PostgreSQL's catalog, so a new table that points
# at trips fails there until it is accounted for here and in the SQL functions).
TRIP_REFERENCES = {
    "trips_leg.trip_id": "moved (join: as the author's own legs)",
    "trips_stop.trip_id": "moved (join: left behind, the survivor's itinerary is its owner's)",
    "trips_tripparticipant.trip_id": "moved if not on the survivor (join: not carried)",
    "trips_tripnote.trip_id": "moved",
    "trips_trackcontribution.trip_id": "moved",
    "trips_triptag.trip_id": "moved; a tag the survivor has already is dropped",
    "trips_reviewflag.trip_id": "moved (join: dropped with the trip)",
    "trips_tripdetection.trip_id": "moved if the survivor has none, else dropped and remembered",
    "trips_tripsheetlink.trip_id": "repointed for the survivor's owner, else cleared",
    "trips_tripsheetrecord.trip_id": "repointed for the survivor's owner, else cleared",
    "trips_tripduplicatedismissal.trip_a_id": "deleted with the trip",
    "trips_tripduplicatedismissal.trip_b_id": "deleted with the trip",
    "media_media.trip_id": "moved; files linked into the survivor's folder",
    "media_photoupload.trip_id": "repointed",
    "stats_territoryvisit.trip_id": "deleted with the trip; the survivor's refreshed",
    "stats_tripterritorystate.trip_id": "deleted with the trip; the survivor's refreshed",
}
# Legs move in place, so whatever points at a leg keeps pointing at it.
LEG_REFERENCES = {
    "trips_route.leg_id": "kept (route versions untouched)",
    "trips_legparticipantoverride.leg_id": "kept (join: rewritten to people on the survivor)",
    "trips_stop.leg_id": "kept (join: the stop stays behind)",
    "trips_mapmatch.leg_id": "kept",
    "media_media.leg_id": "kept",
    "flights_flightlink.leg_id": "kept",
}
STOP_REFERENCES = {
    "trips_leg.origin_stop_id": "kept (join: cleared, the place name kept as the label)",
    "trips_leg.destination_stop_id": "kept (join: cleared, the place name kept as the label)",
    "media_media.stop_id": "kept (join: cleared)",
}
# Trip ids held without a foreign key.
UNLINKED_TRIP_IDS = {
    "public_publictripsnapshot.trip_id": "deleted; the survivor's is rebuilt (D-420)",
    "public_publictripstate.trip_id": "deleted with the other trip (trigger); survivor queued",
    "trips_transferoffer.object_id": "a pending offer for either trip refuses the merge",
    "accounts_auditlog.object_id": "history, kept",
}

_RANKS = [Visibility.PRIVATE, Visibility.PARTICIPANTS, Visibility.FAMILY, Visibility.PUBLIC]


def narrower(a: str, b: str) -> str:
    return _RANKS[min(_RANKS.index(a), _RANKS.index(b))]


def kind_of(survivor: Trip, other: Trip) -> str:
    return MERGE if survivor.owner_id == other.owner_id else JOIN


def allowed(user, survivor: Trip, other: Trip) -> bool:
    if kind_of(survivor, other) == MERGE:
        return policy.can_merge_trips(user, survivor, other)
    return policy.can_join_trip(user, survivor, other)


def default_survivor(user, a: Trip, b: Trip) -> tuple[Trip, Trip]:
    """(survivor, other): of one owner's two trips, the one made first stays (phases.md 8.3);
    of two owners' trips, the one that isn't the caller's (they join theirs into it), else the
    one made first."""
    if a.owner_id != b.owner_id:
        if a.owner_id == user.pk:
            return b, a
        if b.owner_id == user.pk:
            return a, b
    return (a, b) if (a.created_at, a.pk) <= (b.created_at, b.pk) else (b, a)


# --- Preview ------------------------------------------------------------------------------------


def _names(user_ids) -> dict[int, dict]:
    rows = UserDirectory.objects.filter(pk__in=set(user_ids)).values("id", "display_name")
    found = {row["id"]: row for row in rows}
    return {uid: found.get(uid, {"id": uid, "display_name": ""}) for uid in user_ids}


def _people_refs(person_ids) -> list[dict]:
    rows = Person.objects.filter(pk__in=set(person_ids)).values("id", "display_name", "nickname")
    return sorted(rows, key=lambda p: (p["display_name"].lower(), p["id"]))


def _trip_people(trip: Trip) -> set[int]:
    trip_level = TripParticipant.objects.filter(trip=trip).values_list("person_id", flat=True)
    on_legs = LegParticipantOverride.objects.filter(leg__trip=trip, include=True).values_list(
        "person_id", flat=True
    )
    return set(trip_level) | set(on_legs)


def _accounts() -> dict[int, int | None]:
    """Active accounts and their persons (the family directory)."""
    rows = UserDirectory.objects.filter(is_active=True).values_list("pk", "person_id")
    return dict(rows)


def audience(owner_id: int, visibility: str, people: set[int], accounts) -> set[int]:
    """The accounts that can read a trip (§6.2), from its owner, visibility and people."""
    if visibility in (Visibility.FAMILY, Visibility.PUBLIC):
        return set(accounts) | {owner_id}
    seen = {owner_id}
    if visibility == Visibility.PARTICIPANTS:
        seen |= {uid for uid, person in accounts.items() if person is not None and person in people}
    return seen


def _local_day(when: dt.datetime | None, zone: str) -> dt.date | None:
    if when is None:
        return None
    try:
        return when.astimezone(zoneinfo.ZoneInfo(zone) if zone else dt.UTC).date()
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        return when.astimezone(dt.UTC).date()


def _place_names(stop_ids) -> dict[int, str]:
    stops = Stop.objects.filter(pk__in=set(stop_ids)).values_list("pk", "place__name")
    return {pk: name or "" for pk, name in stops}


def _ends(leg: Leg, names: dict[int, str]) -> tuple[str, str]:
    if leg.origin_airport_id or leg.destination_airport_id:
        return (f"airport:{leg.origin_airport_id}", f"airport:{leg.destination_airport_id}")
    return (
        (names.get(leg.origin_stop_id) or leg.origin_label).strip().lower(),
        (names.get(leg.destination_stop_id) or leg.destination_label).strip().lower(),
    )


def _label(leg: Leg, names: dict[int, str]) -> str:
    origin = names.get(leg.origin_stop_id) or leg.origin_label
    destination = names.get(leg.destination_stop_id) or leg.destination_label
    if leg.mode == "flight" and leg.flight_number:
        return " ".join(filter(None, [leg.flight_number, f"{origin} → {destination}".strip()]))
    return f"{origin or '?'} → {destination or '?'}"


def _duplicate_legs(mine: list[Leg], theirs: list[Leg], names: dict[int, str]) -> list[list[int]]:
    """Legs that look like the same journey (same mode, same local start day, same ends or the
    same flight number): kept both, shown so the user can delete one afterwards."""
    pairs = []
    for a in mine:
        for b in theirs:
            day_a = _local_day(a.start_utc, a.start_tz)
            if a.mode != b.mode or day_a is None or day_a != _local_day(b.start_utc, b.start_tz):
                continue
            same_flight = bool(a.flight_number) and a.flight_number == b.flight_number
            ends = _ends(a, names)
            if same_flight or (all(ends) and ends == _ends(b, names)):
                pairs.append([a.pk, b.pk])
    return pairs


def _leg_people(trip: Trip, legs: list[Leg], trip_level: set[int]) -> dict[int, set[int]]:
    from .services import author_people

    authors = author_people({leg.author_id for leg in legs})
    overrides: dict[int, dict[int, bool]] = {}
    for o in LegParticipantOverride.objects.filter(leg__trip=trip):
        overrides.setdefault(o.leg_id, {})[o.person_id] = o.include
    people = {}
    for leg in legs:
        if leg.participant_scope == Leg.ParticipantScope.AUTHOR:
            base = {authors.get(leg.author_id)} - {None}
        else:
            base = set(trip_level)
        for person_id, include in overrides.get(leg.pk, {}).items():
            (base.add if include else base.discard)(person_id)
        people[leg.pk] = base
    return people


def _trip_ref(trip: Trip, owners: dict[int, dict]) -> dict:
    return {
        "id": trip.pk,
        "title": trip.title,
        "start_date": trip.start_date,
        "end_date": trip.end_date,
        "visibility": trip.visibility,
        "owner": owners[trip.owner_id],
        "created_at": trip.created_at,
    }


def _refusal(user, survivor: Trip, other: Trip, owners: dict[int, dict]) -> str:
    if Trip.Status.CANDIDATE in (survivor.status, other.status):
        return "Only confirmed trips are merged here; suggested trips are merged in Review."
    if kind_of(survivor, other) == MERGE:
        if not (policy.can_merge_trip(user, survivor) and policy.can_merge_trip(user, other)):
            name = owners[survivor.owner_id]["display_name"]
            return f"Only {name}, who made both trips, can merge them."
        return "These trips can't be merged."
    survivor_owner = owners[survivor.owner_id]["display_name"]
    other_owner = owners[other.owner_id]["display_name"]
    if other.owner_id != user.pk:
        if survivor.owner_id == user.pk:
            return (
                f"{other_owner}'s trip can only be added to yours by {other_owner}, "
                "from their trip."
            )
        return f"Only {other_owner} can add their trip to {survivor_owner}'s."
    if not policy.can_contribute(user, survivor):
        return f"You're not on {survivor_owner}'s trip. Ask {survivor_owner} to add you first."
    if survivor.visibility == Visibility.PUBLIC and other.visibility != Visibility.PUBLIC:
        return (
            f"{survivor_owner}'s trip is public, so your trip's content would be on a public "
            f"page. Ask {survivor_owner} to make it non-public first."
        )
    return "You can't add this trip to that one."


def preview(user, survivor: Trip, other: Trip) -> dict[str, Any]:
    """What merging `other` into `survivor` (or joining it) will do, as the caller sees it."""
    if survivor.pk == other.pk:
        raise invalid("pick two different trips")
    kind = kind_of(survivor, other)
    is_join = kind == JOIN
    ok = allowed(user, survivor, other)
    owners = _names({survivor.owner_id, other.owner_id})

    s_legs = list(Leg.objects.filter(trip=survivor).order_by("sequence", "pk"))
    o_legs = list(Leg.objects.filter(trip=other).order_by("sequence", "pk"))
    o_stops = list(Stop.objects.filter(trip=other).select_related("place").order_by("pk"))
    names = _place_names(
        [s for leg in s_legs + o_legs for s in (leg.origin_stop_id, leg.destination_stop_id) if s]
    )
    routes = Counter(Route.objects.filter(leg__in=o_legs).values_list("leg_id", flat=True))
    s_trip_level = set(
        TripParticipant.objects.filter(trip=survivor).values_list("person_id", flat=True)
    )
    o_trip_level = set(
        TripParticipant.objects.filter(trip=other).values_list("person_id", flat=True)
    )
    s_people, o_people = _trip_people(survivor), _trip_people(other)

    notes = list(TripNote.objects.filter(trip=other).values_list("author_id", flat=True))
    photos = list(Media.objects.filter(trip=other).values_list("author_id", flat=True))
    tracks = list(TrackContribution.objects.filter(trip=other).values_list("author_id", flat=True))
    survivor_tags = set(TripTag.objects.filter(trip=survivor).values_list("tag_id", flat=True))
    o_tags = list(TripTag.objects.filter(trip=other).select_related("tag").order_by("tag__name"))
    flags = ReviewFlag.objects.filter(trip=other, resolved_at__isnull=True).count()
    links = TripSheetLink.objects.filter(trip=other).count()  # the caller's own only (RLS)

    new_author = {
        leg.pk: (leg.author_id if leg.is_contribution or not is_join else user.pk) for leg in o_legs
    }
    leg_people_dropped = []
    if is_join:
        from .services import author_people

        author_person = author_people(set(new_author.values()))
        for leg_id, on_leg in _leg_people(other, o_legs, o_trip_level).items():
            mine = author_person.get(new_author[leg_id])
            dropped = {p for p in on_leg if p not in s_people and p != mine}
            if dropped:
                leg_people_dropped.append({"leg_id": leg_id, "people": _people_refs(dropped)})
        people_after = s_people
        visibility_after = survivor.visibility
        dates_after = (survivor.start_date, survivor.end_date)
    else:
        people_after = s_people | o_people
        visibility_after = narrower(survivor.visibility, other.visibility)
        dates_after = (
            min(survivor.start_date, other.start_date),
            max(survivor.end_date, other.end_date),
        )

    # Contributions whose authors won't be on the survivor afterwards: frozen there; its owner
    # may delete them (Q-16).
    authors = set(notes) | set(photos) | set(tracks) | {t.author_id for t in o_tags}
    authors |= {new_author[leg.pk] for leg in o_legs if leg.is_contribution or is_join}
    accounts = _accounts()
    frozen = sorted(
        a
        for a in authors
        if a != survivor.owner_id and (accounts.get(a) is None or accounts[a] not in people_after)
    )

    before_s = audience(survivor.owner_id, survivor.visibility, s_people, accounts)
    before_o = audience(other.owner_id, other.visibility, o_people, accounts)
    after = audience(survivor.owner_id, visibility_after, people_after, accounts)
    everyone = _names(before_s | before_o | after | set(frozen))

    def refs(ids) -> list[dict]:
        return sorted(
            (everyone[i] for i in ids), key=lambda u: (u["display_name"].lower(), u["id"])
        )

    body: dict[str, Any] = {
        "kind": kind,
        "allowed": ok,
        "refusal": None if ok else _refusal(user, survivor, other, owners),
        "can_swap": allowed(user, other, survivor),
        "survivor": _trip_ref(survivor, owners),
        "other": _trip_ref(other, owners),
        "result": {
            "title": survivor.title,
            "start_date": dates_after[0],
            "end_date": dates_after[1],
            "visibility": visibility_after,
        },
        "legs": [
            {
                "id": leg.pk,
                "mode": leg.mode,
                "label": _label(leg, names),
                "start_utc": leg.start_utc,
                "author": _names({new_author[leg.pk]})[new_author[leg.pk]],
                "becomes": "contribution" if (leg.is_contribution or is_join) else "core",
                "route_versions": routes.get(leg.pk, 0),
            }
            for leg in o_legs
        ],
        "duplicate_legs": _duplicate_legs(s_legs, o_legs, names),
        "stops_moved": 0 if is_join else len(o_stops),
        "stops_left_behind": (
            [{"id": s.pk, "name": s.place.name or "Unnamed place"} for s in o_stops]
            if is_join
            else []
        ),
        "notes": len(notes) + (1 if is_join and other.notes.strip() else 0),
        "trip_notes": "note"
        if is_join and other.notes.strip()
        else (
            "appended"
            if not is_join and other.notes.strip() and other.notes != survivor.notes
            else "none"
        ),
        "photos": len(photos),
        "tracks": len(tracks),
        "tags": [
            {"name": t.tag.name, "author": _names({t.author_id})[t.author_id]}
            for t in o_tags
            if t.tag_id not in survivor_tags
        ],
        "tags_already_there": sum(1 for t in o_tags if t.tag_id in survivor_tags),
        "people_added": [] if is_join else _people_refs(o_trip_level - s_trip_level),
        "people_not_carried": _people_refs(o_people - s_people) if is_join else [],
        "leg_people_dropped": leg_people_dropped,
        "review_flags": flags,
        "review_flags_fate": "dropped" if is_join else "moved",
        "sheet_links": links,
        "sheet_links_fate": "cleared" if is_join else "moved",
        "frozen_authors": refs(frozen),
        "audience": {
            "survivor_gains": refs(after - before_s),
            "survivor_loses": refs(before_s - after),
            "other_gains": refs(after - before_o),
            "other_loses": refs(before_o - after),
        },
    }
    state = {
        "body": body,
        "updated": [survivor.updated_at, other.updated_at],
        "survivor_legs": [leg.pk for leg in s_legs],
        "people": [sorted(s_people), sorted(o_people)],
    }
    body["seen"] = hashlib.sha256(
        json.dumps(state, sort_keys=True, default=str).encode()
    ).hexdigest()[:32]
    return body


# --- Apply ----------------------------------------------------------------------------------


def _lock(*trip_ids: int) -> None:
    """Merges of the same trips wait for each other, so a preview checked inside the lock still
    describes what the function will find (it locks the rows itself too)."""
    with connection.cursor() as cursor:
        for trip_id in sorted(trip_ids):
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"trips_merge:{trip_id}"]
            )


_SQL_ERRORS = {
    "42501": (403, "not allowed"),
    "55006": (409, "a transfer of one of these trips is waiting for an answer"),
    "23514": (422, "these trips can't be merged"),
}


def apply(user, kind: str, survivor: Trip, other: Trip, seen: str) -> dict[str, Any]:
    """Merge or join, after checking that the preview the user saw (`seen`) still holds."""
    function = {MERGE: "app.merge_trips", JOIN: "app.join_trip"}[kind]
    with transaction.atomic():
        _lock(survivor.pk, other.pk)
        survivor.refresh_from_db()
        other.refresh_from_db()
        current = preview(user, survivor, other)
        if current["kind"] != kind or not current["allowed"]:
            raise TripError(403, current["refusal"] or "not allowed")
        if current["seen"] != seen:
            raise TripError(409, "the trips changed since the preview; look again")
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(f"SELECT {function}(%s, %s)", [survivor.pk, other.pk])
                result = cursor.fetchone()[0]
        except DatabaseError as error:
            state = getattr(error.__cause__, "sqlstate", "")
            if state in _SQL_ERRORS:
                raise TripError(*_SQL_ERRORS[state]) from None
            raise
        if isinstance(result, str):
            result = json.loads(result)
        for photo in result["photos"]:
            for old, new in photo["files"]:
                if old and new and old != new:
                    store.adopt(old, new)
        other_id = other.pk
        transaction.on_commit(lambda: store.delete_trip_dir(other_id))
        request_refresh(survivor.owner_id)
    return result
