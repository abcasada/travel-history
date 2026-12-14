"""Applying a re-imported trip sheet to a trip that was edited in the app (work-order item 43g,
trip-sheet.md §28.14, D-280).

A re-import never changes a trip edited in the app since its last import (rule 7): it raises a
`review_flag(source_changed)` holding the batch, record and diff (`commit.flag_for_review`).
Here the trip's owner looks at that sheet again, diffed against the trip as it is *now*, and
applies all of it, part of it, or none of it ("keep the app's version"). Nothing is silent:

- the diff is recomputed on every look; a trip changed since the look (`seen`) is refused (409)
  and a flag whose sheet was replaced by a newer import is refused too (it points at the newer
  flag), so an outdated diff is never applied;
- writes go through `Writer` (the importer's own path, `travel.trips.services` with
  `in_app=False`), picked rows only; route versions are never recomputed (rule 5); rows the sheet
  no longer has are removed only when ticked one by one (rule 6); contributed legs are never
  touched;
- afterwards the link points at this sheet version (a later identical re-import is "identical"),
  the trip still counts as edited in the app (so a later *changed* sheet comes back here instead
  of overwriting what the user kept), the flag and any older sheet flags it replaces resolve, and
  the audit log records who applied what.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field

from django.db import connection, transaction
from django.utils import timezone

from travel.core import policy
from travel.history.models import ImportBatch

from ..models import ReviewFlag, Stop, Trip, TripSheetLink, TripSheetRecord
from ..services import TripError, guarded_write
from . import plan as p
from .commit import Options, Selection, Writer, _lock, same_instant

CURRENT = "current"  # can be applied
NEWER_SHEET = "newer_sheet"  # a later import of this trip's tab says something else
RESOLVED = "resolved"  # already applied, kept or marked reviewed
GONE = "gone"  # the sheet's link no longer stands for this trip, or its tab can't be read

MESSAGES = {
    NEWER_SHEET: "A newer spreadsheet for this trip was imported since; review that one instead.",
    RESOLVED: "This flag is already resolved.",
    GONE: "This spreadsheet no longer stands for this trip (it was deleted or re-created).",
}


class ApplyError(Exception):
    def __init__(self, status: int, message: str, details: dict | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.details = details or {}


@dataclass
class SheetReview:
    flag: ReviewFlag
    trip: Trip
    state: str
    record: TripSheetRecord | None = None
    link: TripSheetLink | None = None
    newer_flag_id: int | None = None
    diff: dict = field(default_factory=dict)
    leg_needs: dict[str, list[str]] = field(default_factory=dict)

    @property
    def message(self) -> str:
        return MESSAGES.get(self.state, "")

    @property
    def trip_changed(self) -> bool:
        """The trip was saved again after the flag was raised (the diff is today's anyway)."""
        return self.trip.updated_at > self.flag.created_at

    @property
    def unknown_people(self) -> list[str]:
        return list(self.record.content.get("unknown_people") or []) if self.record else []


def is_sheet_flag(flag: ReviewFlag) -> bool:
    return (
        flag.reason == ReviewFlag.Reason.SOURCE_CHANGED
        and (flag.details or {}).get("source") == "trip_sheet"
    )


def sheet_flag(user, flag_id: int) -> ReviewFlag:
    """A trip-sheet review flag the caller may apply, else 404 (as for resolving a flag)."""
    flag = ReviewFlag.objects.select_related("trip").filter(pk=flag_id).first()
    if (
        flag is None
        or not is_sheet_flag(flag)
        or not policy.can_apply_sheet_version(user, flag.trip)
    ):
        raise ApplyError(404, "flag not found")
    return flag


def review(user, flag: ReviewFlag) -> SheetReview:
    """The flag's sheet against the trip as it is now, and whether it can still be applied."""
    trip = Trip.objects.get(pk=flag.trip_id)
    out = SheetReview(flag=flag, trip=trip, state=CURRENT)
    # Own-only rows: someone else's sheet is never read (row-level security hides it).
    out.record = TripSheetRecord.objects.filter(
        pk=flag.details.get("record_id"), owner_id=user.pk
    ).first()
    if out.record is not None:
        out.link = TripSheetLink.objects.filter(owner_id=user.pk, key=out.record.key).first()
    if flag.resolved_at is not None:
        out.state = RESOLVED
    elif out.record is None or out.link is None or out.link.trip_id != trip.pk:
        out.state = GONE
    else:
        newer = newer_record(user, out.record)
        if newer is not None:
            out.state = NEWER_SHEET
            out.newer_flag_id = (
                ReviewFlag.objects.filter(
                    trip=trip,
                    reason=ReviewFlag.Reason.SOURCE_CHANGED,
                    resolved_at__isnull=True,
                    details__content_hash=newer.content_hash,
                )
                .values_list("pk", flat=True)
                .first()
            )
    if out.state == CURRENT and out.record is not None:
        out.diff = p.diff(out.record.content, trip)
        out.leg_needs = leg_needs(out.record.content, out.diff, trip)
    return out


def newer_record(user, record: TripSheetRecord) -> TripSheetRecord | None:
    """The latest committed tab with this key, if it came after this one and says something
    else. A later import of the same content doesn't make the flag stale; a later import of the
    version already applied does (the newest sheet is what the user means now)."""
    if record.committed_at is None:
        return None
    latest = (
        TripSheetRecord.objects.filter(owner_id=user.pk, key=record.key)
        .exclude(outcome=TripSheetRecord.Outcome.PENDING)
        .exclude(committed_at__isnull=True)
        .order_by("-committed_at", "-pk")
        .first()
    )
    if (
        latest is None
        or latest.pk == record.pk
        or latest.committed_at is None  # excluded by the query
        or latest.committed_at <= record.committed_at
    ):
        return None
    return None if latest.content_hash == record.content_hash else latest


def leg_needs(content: dict, diff: dict, trip: Trip) -> dict[str, list[str]]:
    """Leg sheet key -> the new stops (sheet keys) it starts or ends at, which must be applied
    with it."""
    on_trip = set(
        Stop.objects.filter(trip=trip).exclude(sheet_key="").values_list("sheet_key", flat=True)
    )
    shown = {r["sheet_key"] for k in ("added", "changed") for r in diff["legs"][k]}
    needs = {}
    for sheet_leg in content["legs"]:
        if sheet_leg["sheet_key"] not in shown:
            continue
        keys = [
            key
            for key in (sheet_leg.get("origin_key"), sheet_leg.get("destination_key"))
            if key is not None and key not in on_trip
        ]
        if keys:
            needs[sheet_leg["sheet_key"]] = list(dict.fromkeys(keys))
    return needs


def everything(diff: dict) -> Selection:
    """Every change the diff shows (removals stay a separate, explicit choice)."""
    return Selection(
        trip_fields={c["field"] for c in diff["trip"]},
        people=set(diff["people_added"]),
        tags=set(diff["tags_added"]),
        stops={r["sheet_key"] for k in ("added", "changed") for r in diff["stops"][k]},
        legs={r["sheet_key"] for k in ("added", "changed") for r in diff["legs"][k]},
    )


def check_choice(choice: Selection, rev: SheetReview) -> None:
    """Only what the current diff shows can be picked (422 names what isn't)."""
    offered = everything(rev.diff)
    kept_stops = {r["stop_id"] for r in rev.diff["stops"]["kept"]}
    kept_legs = {r["leg_id"] for r in rev.diff["legs"]["kept"]}
    wrong = {
        "trip_fields": sorted(choice.trip_fields - offered.trip_fields),
        "people": sorted(choice.people - offered.people),
        "tags": sorted(choice.tags - offered.tags),
        "stops": sorted(choice.stops - offered.stops),
        "legs": sorted(choice.legs - offered.legs),
        "remove_stops": sorted(choice.remove_stops - kept_stops),
        "remove_legs": sorted(choice.remove_legs - kept_legs),
    }
    wrong = {k: v for k, v in wrong.items() if v}
    if wrong:
        raise ApplyError(422, "not among this sheet's changes; review again", {"unknown": wrong})
    missing = sorted(
        {key for leg in choice.legs for key in rev.leg_needs.get(leg, [])} - choice.stops
    )
    if missing:
        raise ApplyError(
            422, "a picked leg starts or ends at a new stop that isn't picked", {"stops": missing}
        )


def summary(choice: Selection) -> dict:
    return {
        "trip_fields": sorted(choice.trip_fields),
        "people": sorted(choice.people),
        "tags": sorted(choice.tags),
        "stops": sorted(choice.stops),
        "legs": sorted(choice.legs),
        "removed_stops": sorted(choice.remove_stops),
        "removed_legs": sorted(choice.remove_legs),
    }


@dataclass
class Applied:
    flag: ReviewFlag
    trip: Trip
    applied: dict
    declined: dict
    resolved_flag_ids: list[int]


def apply(
    user,
    flag: ReviewFlag,
    choice: Selection,
    *,
    seen: dt.datetime | None,
    create_people: bool = False,
) -> Applied:
    """Apply the picked part of the flag's sheet (nothing picked = keep the app's version), in
    one savepoint. 409 if the flag can't be applied any more or the trip changed since `seen`
    (the review's `trip_updated_at`); 422 for a pick the current diff doesn't offer."""
    with transaction.atomic():
        _lock(user.pk)  # the same per-user lock as a sheet commit: no import runs meanwhile
        rev = review(user, flag)
        if rev.state != CURRENT:
            raise ApplyError(
                409, rev.message, {"state": rev.state, "newer_flag_id": rev.newer_flag_id}
            )
        if not same_instant(seen, rev.trip.updated_at):
            raise ApplyError(
                409,
                "the trip changed since you looked at the sheet's changes; look again",
                {"state": "trip_changed"},
            )
        check_choice(choice, rev)
        record, trip = rev.record, rev.trip
        assert record is not None and rev.link is not None  # state CURRENT implies both
        batch = ImportBatch.objects.get(pk=record.import_batch_id)
        options = Options(create_people={record.pk} if create_people else set())
        try:
            Writer(user, batch, record, options).update(trip, only=choice)
        except TripError as error:
            raise ApplyError(error.status, error.message) from None
        now = timezone.now()
        with guarded_write():
            TripSheetLink.objects.filter(pk=rev.link.pk).update(
                last_record=record, applied_hash=record.content_hash, applied_at=now, updated_at=now
            )
            # Still edited in the app: what the user kept must win over the next changed sheet
            # too, which comes back here rather than updating the trip (rule 7).
            Trip.objects.filter(pk=trip.pk).update(
                edited_in_app_at=now + dt.timedelta(microseconds=1)
            )
        applied = summary(choice)
        declined = summary(_minus(everything(rev.diff), choice))
        resolved = _resolve(user, flag, record, now, applied)
        _audit(
            user,
            trip,
            {
                "flag_id": flag.pk,
                "record_id": record.pk,
                "import_batch_id": record.import_batch_id,
                "tab": record.tab_name,
                "content_hash": record.content_hash,
                "applied": applied,
                "declined": declined,
                "resolved_flags": resolved,
            },
        )
        trip.refresh_from_db()
        flag.refresh_from_db()
    return Applied(flag, trip, applied, declined, resolved)


def _audit(user, trip: Trip, details: dict) -> None:
    """Append to the audit log as the caller (its insert policy: actor = app.user_id()). A plain
    INSERT: the app may read audit rows back only in the transaction that wrote them, and inside
    a savepoint the row's xmin is the subtransaction's, so Django's RETURNING would be refused."""
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO accounts_auditlog (actor_id, action, object_type, object_id, at, details)"
            " VALUES (%s, 'trip_sheet_apply', 'trips.trip', %s, now(), %s::jsonb)",
            [user.pk, str(trip.pk), json.dumps(details)],
        )


def _minus(a: Selection, b: Selection) -> Selection:
    return Selection(
        trip_fields=a.trip_fields - b.trip_fields,
        people=a.people - b.people,
        tags=a.tags - b.tags,
        stops=a.stops - b.stops,
        legs=a.legs - b.legs,
    )


def _resolve(
    user, flag: ReviewFlag, record: TripSheetRecord, now: dt.datetime, applied: dict
) -> list[int]:
    """This flag, and older open flags from earlier imports of the same tab (this sheet
    replaces them); the trip leaves the review list when no open flag is left."""
    resolved = [flag.pk]
    older = ReviewFlag.objects.filter(
        trip_id=flag.trip_id,
        reason=ReviewFlag.Reason.SOURCE_CHANGED,
        resolved_at__isnull=True,
        details__source="trip_sheet",
        created_at__lt=flag.created_at,
    ).exclude(pk=flag.pk)
    keys = dict(
        TripSheetRecord.objects.filter(
            pk__in=[f.details.get("record_id") for f in older], owner_id=user.pk
        ).values_list("pk", "key")
    )
    resolved += [f.pk for f in older if keys.get(f.details.get("record_id")) == record.key]
    with guarded_write():
        ReviewFlag.objects.filter(pk=flag.pk).update(
            resolved_at=now,
            resolved_by=user,
            details={**flag.details, "applied": {**applied, "at": now.isoformat()}},
        )
        ReviewFlag.objects.filter(pk__in=resolved[1:]).update(resolved_at=now, resolved_by=user)
        if not ReviewFlag.objects.filter(trip_id=flag.trip_id, resolved_at__isnull=True).exists():
            Trip.objects.filter(pk=flag.trip_id).update(needs_review=False)
    return resolved
