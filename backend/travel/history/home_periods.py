"""Home periods: writing detected suggestions, gap/overlap validation, and what a change means
for daily coverage (home-history.md §10.1-§10.2; work-order item 15, T9; D-160).

In-app decisions beat derived data (rule 7): detection only ever adds, updates or removes rows
that are still `suggested` and came from detection. Confirmed, edited (an edited suggestion is
confirmed) and manually entered periods are never touched, and a suggestion they already cover
isn't made. A rejected suggestion stays as a `rejected` row and suppresses the same suggestion
(same kind, same site, dates within `MATCH_DAYS`) on later runs.

Home locations are among the most sensitive data here: nothing in this module logs a location,
an address or a date, and nothing sends them anywhere (rule 13).
"""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass, field
from typing import Any

from django.contrib.gis.geos import Point
from django.db import connection
from django.utils import timezone

from . import home_detection as detection
from .models import DetectionRun, HomePeriod

log = logging.getLogger(__name__)

MATCH_DAYS = 7  # a later run's suggestion is "the same" when both ends moved at most this much
SAME_SITE_M = detection.EPS_M
COVERED_SITE_M = 250.0  # a confirmed pin this close to a suggestion stands for the same place
LOCK = 0x54384850  # first key of the per-owner transaction lock around a detection run

Status = HomePeriod.Status
Kind = HomePeriod.Kind
Source = HomePeriod.Source


# --- Date ranges ---------------------------------------------------------------------------


def bounds(valid_from: dt.date | None, valid_to: dt.date | None) -> tuple[dt.date, dt.date]:
    """Inclusive bounds; an open end reaches the end of time."""
    return valid_from or dt.date.min, valid_to or dt.date.max


def overlap(a: tuple[dt.date, dt.date], b: tuple[dt.date, dt.date]) -> tuple[dt.date, dt.date]:
    return max(a[0], b[0]), min(a[1], b[1])


def overlaps(a: tuple[dt.date, dt.date], b: tuple[dt.date, dt.date]) -> bool:
    lo, hi = overlap(a, b)
    return lo <= hi


def _near(a: dt.date | None, b: dt.date | None, days: int) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs((a - b).days) <= days


def _metres(point: Point | None, lon: float, lat: float) -> float:
    if point is None:
        return float("inf")
    return detection.metres((point.x, point.y), (lon, lat))


def _covered(rng: tuple[dt.date, dt.date], ranges: list[tuple[dt.date, dt.date]]) -> bool:
    """Whether the union of `ranges` covers every day of `rng`."""
    day = rng[0]
    for lo, hi in sorted(ranges):
        if lo > day:
            return False
        if hi >= day:
            if hi >= rng[1]:
                return True
            day = hi + dt.timedelta(days=1)
    return False


# --- Detection runs ------------------------------------------------------------------------


@dataclass
class WriteSummary:
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    removed: int = 0
    skipped_rejected: int = 0
    skipped_confirmed: int = 0


def _same(row: HomePeriod, s: detection.Suggestion) -> bool:
    return (
        row.kind == s.kind
        and _metres(row.point, s.lon, s.lat) <= SAME_SITE_M
        and _near(row.valid_from, s.valid_from, MATCH_DAYS)
        and _near(row.valid_to, s.valid_to, MATCH_DAYS)
    )


def _covered_by_confirmed(s: detection.Suggestion, confirmed: list[HomePeriod]) -> bool:
    """A confirmed period of the same kind already says this: one at the same place overlaps
    it, or (homes) confirmed homes cover every day of it."""
    rng = bounds(s.valid_from, s.valid_to)
    same_kind = [p for p in confirmed if p.kind == s.kind]
    for p in same_kind:
        if overlaps(rng, bounds(p.valid_from, p.valid_to)) and (
            _metres(p.point, s.lon, s.lat) <= COVERED_SITE_M
        ):
            return True
    if s.kind == Kind.HOME:
        return _covered(rng, [bounds(p.valid_from, p.valid_to) for p in same_kind])
    return False


def write_suggestions(
    owner_id: int, person_id: int, suggestions: list[detection.Suggestion]
) -> WriteSummary:
    """Make the person's open detected suggestions match `suggestions`. Updates and deletes
    re-check `status = suggested` in the statement, so a suggestion the user confirms or rejects
    while a run is under way keeps the user's decision."""
    summary = WriteSummary()
    rows = list(HomePeriod.objects.filter(person_id=person_id, managed_by_id=owner_id))
    confirmed = [r for r in rows if r.status == Status.CONFIRMED]
    rejected = [r for r in rows if r.status == Status.REJECTED and r.source != Source.MANUAL]
    open_rows = [r for r in rows if r.status == Status.SUGGESTED and r.source != Source.MANUAL]
    kept: set[int] = set()
    for s in suggestions:
        if any(_same(r, s) for r in rejected):
            summary.skipped_rejected += 1
            continue
        if _covered_by_confirmed(s, confirmed):
            summary.skipped_confirmed += 1
            continue
        values = {
            "point": Point(round(s.lon, 6), round(s.lat, 6), srid=4326),
            "valid_from": s.valid_from,
            "valid_to": s.valid_to,
            "from_precision": s.from_precision,
            "to_precision": s.to_precision,
            "evidence": s.evidence,
        }
        match = next((r for r in open_rows if r.pk not in kept and _same(r, s)), None)
        if match is None:
            HomePeriod.objects.create(
                person_id=person_id,
                managed_by_id=owner_id,
                kind=s.kind,
                status=Status.SUGGESTED,
                source=Source.DETECTED,
                **values,
            )
            summary.created += 1
            continue
        kept.add(match.pk)
        current: dict[str, Any] = {
            "point": match.point,
            "valid_from": match.valid_from,
            "valid_to": match.valid_to,
            "from_precision": match.from_precision,
            "to_precision": match.to_precision,
            "evidence": match.evidence,
        }
        changed = any(
            (current[k].coords != v.coords) if k == "point" and current[k] else current[k] != v
            for k, v in values.items()
        )
        if changed:
            HomePeriod.objects.filter(pk=match.pk, status=Status.SUGGESTED).update(
                updated_at=timezone.now(), **values
            )
            summary.updated += 1
        else:
            summary.unchanged += 1
    stale = [r.pk for r in open_rows if r.pk not in kept]
    if stale:
        summary.removed = HomePeriod.objects.filter(pk__in=stale, status=Status.SUGGESTED).delete()[
            0
        ]
    return summary


def run(owner_id: int) -> dict:
    """Detect the owner's home periods and update their suggestions (job body `home_periods`
    and the run after an import). Must run inside the owner's RLS transaction. Idempotent."""
    from travel.accounts.models import User

    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [LOCK, owner_id])
    person_id = User.objects.filter(pk=owner_id).values_list("person_id", flat=True).first()
    if person_id is None:
        return {"skipped": "no person"}
    record = DetectionRun.objects.create(
        owner_id=owner_id, params={"kind": "home_periods", **detection.PARAMS}
    )
    suggestions, summary = detection.suggest(owner_id)
    written = write_suggestions(owner_id, person_id, suggestions)
    summary = {**summary, **written.__dict__}
    record.summary = summary
    record.finished_at = timezone.now()
    record.save(update_fields=["summary", "finished_at"])
    return summary


# --- Validation (§10.2) --------------------------------------------------------------------


@dataclass(frozen=True)
class Overlap:
    first_id: int
    second_id: int
    start: dt.date | None  # None: open (since always / still)
    end: dt.date | None


@dataclass(frozen=True)
class Gap:
    after_id: int
    before_id: int
    start: dt.date
    end: dt.date

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1


@dataclass
class Report:
    person_id: int
    gaps: list[Gap] = field(default_factory=list)
    overlaps: list[Overlap] = field(default_factory=list)
    current_ids: list[int] = field(default_factory=list)


def _open(day: dt.date) -> dt.date | None:
    return None if day in (dt.date.min, dt.date.max) else day


def conflicts(
    period: HomePeriod, others: list[HomePeriod]
) -> list[tuple[HomePeriod, tuple[dt.date, dt.date]]]:
    """Confirmed periods of the same person and kind that `period` overlaps, unless both allow
    it. Homes are checked against homes and long stays against long stays: a long stay lies
    inside a home period by definition (§10.1 step 7)."""
    rng = bounds(period.valid_from, period.valid_to)
    found = []
    for other in others:
        if (
            other.pk == period.pk
            or other.person_id != period.person_id
            or other.kind != period.kind
            or other.status != Status.CONFIRMED
        ):
            continue
        if period.overlap_allowed and other.overlap_allowed:
            continue
        o_rng = bounds(other.valid_from, other.valid_to)
        if overlaps(rng, o_rng):
            found.append((other, overlap(rng, o_rng)))
    return found


def report(periods: list[HomePeriod], person_id: int) -> Report:
    """Gaps (days between the first and last confirmed home that no confirmed home covers) and
    overlaps that aren't allowed, for one person's confirmed periods."""
    mine = [p for p in periods if p.person_id == person_id and p.status == Status.CONFIRMED]
    out = Report(person_id)
    seen: set[tuple[int, int]] = set()
    for p in sorted(mine, key=lambda p: p.pk):
        for other, (lo, hi) in conflicts(p, mine):
            key = (min(p.pk, other.pk), max(p.pk, other.pk))
            if key not in seen:
                seen.add(key)
                out.overlaps.append(Overlap(key[0], key[1], _open(lo), _open(hi)))
    homes = sorted(
        (p for p in mine if p.kind == Kind.HOME), key=lambda p: bounds(p.valid_from, p.valid_to)
    )
    reach: tuple[dt.date, int] | None = None  # the latest day covered so far, by which period
    for p in homes:
        lo, hi = bounds(p.valid_from, p.valid_to)
        if reach is not None and lo > reach[0] + dt.timedelta(days=1):
            out.gaps.append(
                Gap(reach[1], p.pk, reach[0] + dt.timedelta(days=1), lo - dt.timedelta(days=1))
            )
        if reach is None or hi > reach[0]:
            reach = (hi, p.pk)
    out.current_ids = [p.pk for p in homes if p.valid_to is None]
    return out


# --- Coverage ------------------------------------------------------------------------------


def coverage_range(
    before: HomePeriod | None, after: HomePeriod | None, own_person_id: int | None
) -> tuple[dt.date | None, dt.date | None] | None:
    """The days whose coverage zone a change can move (coverage takes a day's zone from the
    user's own confirmed home periods, D-140): the union of the old and new ranges of a
    confirmed home of the user's own person. None when the change can't matter; an open end
    is returned as None (the caller clips to the data)."""
    ranges = []
    for p in (before, after):
        if (
            p is not None
            and own_person_id is not None
            and p.person_id == own_person_id
            and p.kind == Kind.HOME
            and p.status == Status.CONFIRMED
            and p.point is not None
        ):
            ranges.append(bounds(p.valid_from, p.valid_to))
    if not ranges:
        return None
    lo = min(r[0] for r in ranges)
    hi = max(r[1] for r in ranges)
    return _open(lo), _open(hi)


def detection_range(
    before: HomePeriod | None, after: HomePeriod | None, own_person_id: int | None
) -> tuple[dt.date | None, dt.date | None] | None:
    """The days whose trips a change can move: trip detection measures from the user's own
    confirmed homes and long stays (trip-detection.md §11 step 1, D-200), so the union of the
    old and new ranges of such a period (a reference reaches a day past its last night). None
    when the change can't matter; an open end is None (to the data's edge)."""
    ranges = []
    for p in (before, after):
        if (
            p is not None
            and own_person_id is not None
            and p.person_id == own_person_id
            and p.kind in (Kind.HOME, Kind.LONG_STAY)
            and p.status == Status.CONFIRMED
            and p.point is not None
        ):
            ranges.append(bounds(p.valid_from, p.valid_to))
    if not ranges:
        return None
    lo = min(r[0] for r in ranges)
    hi = max(r[1] for r in ranges)
    return _open(lo), None if hi == dt.date.max else _open(hi + dt.timedelta(days=1))
