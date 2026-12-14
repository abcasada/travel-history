"""Map-matched routes for drive legs (routing.md §13.3; work-order item 24, D-270).

A match reads the raw points of the leg's points owner (`policy.leg_points_owner_id`) in the
leg's time range, as that owner under RLS, matches them with the self-hosted Valhalla
(`travel.routing.matching`) and saves the result as a **new** frozen route version of kind
`map_matched` (rule 5: nothing is re-routed or overwritten; the GPS version stays). Every
attempt is a `MapMatch` row; a failure keeps the current route and records why.

Triggers:
- `queue_after_confirm(trip)`: a confirmed detected trip's drive and bus legs whose current
  route is still detection's GPS line (`detected.after_confirm`);
- `request(user, leg)`: the "Match to roads" action (`POST /legs/{id}/routes/match`);
- `backfill(user_id)`: the nightly `map_matching` job, a bounded number of confirmed trips'
  unmatched GPS legs per user and run.

The two automatic triggers queue a leg only when its GPS line came from the points owner's own
history (`current_route.created_by` is them: `own_gps_line`). After a transfer the line was made
from the giver's history; matching the recipient's points in that time would replace it with
wherever the recipient was (delta review D-1, D-410). "Match to roads" stays their explicit way.

Matching runs in the worker (`trips.map_match_leg`), one leg at a time across the server
(Valhalla's memory), outside any transaction while Valhalla works. Outside Valhalla's coverage
nothing matches (`outside_coverage`); raw points never go to a hosted provider (rule 13).
"""

from __future__ import annotations

import logging
import time
from typing import Any

from django.conf import settings
from django.contrib.gis.geos import Point
from django.db import IntegrityError, connection, transaction
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange
from django.db.models import Q
from django.utils import timezone

from travel.core import policy
from travel.core.rls import rls_context
from travel.routing import matching, providers
from travel.routing.coverage import valhalla_coverage

from .models import Leg, MapMatch, Route, Trip
from .route_versions import ROAD_MODES, save_route_version
from .services import TripError

log = logging.getLogger(__name__)

# Leg modes matched with the `auto` costing (detected.MAP_MATCH_MODES is the same set).
MATCH_MODES = frozenset({"drive", "bus"})
BACKFILL_LIMIT = 20  # legs queued per user and nightly run
NOTE = "matched to roads from location history"


class AlreadyQueued(Exception):
    pass


def ineligible_reason(leg: Leg) -> str | None:
    """Why this leg can't be matched at all (the API's 422), or None."""
    if leg.mode not in MATCH_MODES or leg.mode not in ROAD_MODES:
        return "only drive and bus legs can be matched to roads"
    if leg.start_utc is None or leg.end_utc is None or leg.end_utc <= leg.start_utc:
        return "the leg needs its start and end times to find its location points"
    return None


def latest(leg: Leg) -> MapMatch | None:
    """The caller's newest attempt for the leg (RLS shows only the points owner's)."""
    return MapMatch.objects.filter(leg=leg).order_by("-created_at", "-id").first()


def request(user, leg: Leg, trigger: str = MapMatch.Trigger.MANUAL) -> MapMatch:
    """Queue a match of `leg` for `user` (its points owner; the caller checked the policy).
    Runs in the caller's transaction: the job is queued only if it commits."""
    from .tasks import map_match_leg

    try:
        with transaction.atomic():
            attempt = MapMatch.objects.create(
                leg=leg,
                owner=user,
                trigger=trigger,
                source_route_id=leg.current_route_id,
                coverage=settings.VALHALLA_COVERAGE,
            )
    except IntegrityError:
        raise AlreadyQueued from None
    map_match_leg.defer(attempt_id=attempt.pk, owner_id=user.pk)
    return attempt


def own_gps_line(leg: Leg, user_id: int) -> bool:
    """The leg's current route is a GPS line made from `user_id`'s own history (D-410): the
    only lines the automatic triggers match."""
    route = leg.current_route
    return route is not None and route.kind == Route.Kind.GPS and route.created_by_id == user_id


def _gps_legs(trip: Trip, user_id: int):
    return Leg.objects.filter(
        trip=trip,
        mode__in=MATCH_MODES,
        current_route__kind=Route.Kind.GPS,
        current_route__created_by_id=user_id,
    ).select_related("trip")


def queue_after_confirm(trip: Trip) -> int:
    """Queue matching for a just-confirmed trip's legs still on detection's GPS line. Runs as
    the trip owner (the confirming request); legs whose points belong to someone else wait for
    their owner's backfill; lines made from someone else's history aren't matched (D-410)."""
    from travel.accounts.models import User

    owner = User.objects.get(pk=trip.owner_id)
    queued = 0
    for leg in _gps_legs(trip, owner.pk):
        if ineligible_reason(leg) or not policy.can_request_map_match(owner, leg):
            continue
        try:
            request(owner, leg, MapMatch.Trigger.CONFIRM)
        except AlreadyQueued:
            continue
        queued += 1
    return queued


def _retryable(attempt: MapMatch) -> bool:
    """A failed attempt is tried again by the backfill when Valhalla was down, or when the
    coverage changed since (North America replacing Kansas can match what Kansas couldn't)."""
    return attempt.status == MapMatch.Status.FAILED and (
        attempt.reason == MapMatch.Reason.UNAVAILABLE
        or attempt.coverage != settings.VALHALLA_COVERAGE
    )


def backfill(user_id: int, limit: int = BACKFILL_LIMIT) -> int:
    """The `map_matching` job body (inside the user's RLS transaction): queue up to `limit` of
    the user's confirmed trips' drive and bus legs whose current route is still a GPS line made
    from the user's own history (D-410)."""
    from travel.accounts.models import User

    user = User.objects.get(pk=user_id)
    legs = (
        Leg.objects.filter(
            mode__in=MATCH_MODES,
            current_route__kind=Route.Kind.GPS,
            current_route__created_by_id=user_id,
            trip__status=Trip.Status.CONFIRMED,
            start_utc__isnull=False,
            end_utc__isnull=False,
        )
        .filter(
            Q(is_contribution=False, trip__owner_id=user_id)
            | Q(is_contribution=True, author_id=user_id)
        )
        .select_related("trip")
        .order_by("id")
    )
    queued = 0
    for leg in legs.iterator():
        if queued >= limit:
            break
        last = latest(leg)
        if last is not None and last.source_route_id == leg.current_route_id:
            if not _retryable(last):
                continue
        if ineligible_reason(leg) or not policy.can_request_map_match(user, leg):
            continue
        try:
            request(user, leg, MapMatch.Trigger.BACKFILL)
        except AlreadyQueued:
            continue
        queued += 1
    return queued


# --- The worker ---------------------------------------------------------------------------------


def load_points(owner_id: int, start, end) -> list[matching.Point]:
    """The owner's raw points in [start, end], oldest first (RLS: only their own)."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT ST_X(geom), ST_Y(geom), floor(extract(epoch FROM ts))::bigint, accuracy_m
              FROM history_locationpoint
             WHERE owner_id = %s AND ts >= %s AND ts <= %s
             ORDER BY ts, id
            """,
            [owner_id, start, end],
        )
        return [(float(x), float(y), int(t), a) for x, y, t, a in cursor.fetchall()]


def _finish(attempt_id: int, owner_id: int, status: str, reason: str = "", **fields) -> dict:
    with rls_context(owner_id):
        MapMatch.objects.filter(pk=attempt_id).update(
            status=status, reason=reason, finished_at=timezone.now(), **fields
        )
    if status == MapMatch.Status.FAILED:
        log.info("map match %s failed: %s", attempt_id, reason)
    return {"status": status, "reason": reason}


def _inside():
    coverage = valhalla_coverage()
    return lambda lon, lat: coverage.covers(Point(lon, lat, srid=4326))


def run(attempt_id: int, owner_id: int, trace=None) -> dict:
    """Match one queued attempt (the `trips.map_match_leg` task). Call outside a transaction:
    the points are read in one, Valhalla is asked outside any, and the version is saved in
    another, after checking the leg's route didn't change meanwhile."""
    from travel.accounts.models import User

    trace = trace or providers.valhalla_trace
    started = time.monotonic()
    failed = MapMatch.Status.FAILED
    with rls_context(owner_id):
        attempt = (
            MapMatch.objects.select_related("leg", "leg__trip")
            .filter(pk=attempt_id, status=MapMatch.Status.QUEUED)
            .first()
        )
        if attempt is None:
            return {"status": "gone"}
        leg = attempt.leg
        user = User.objects.get(pk=owner_id)
        if ineligible_reason(leg) or not policy.can_request_map_match(user, leg):
            reason = MapMatch.Reason.NOT_ELIGIBLE
        elif leg.current_route_id != attempt.source_route_id:
            reason = MapMatch.Reason.SUPERSEDED
        else:
            reason = None
            points = load_points(owner_id, leg.start_utc, leg.end_utc)
    if reason:
        return _finish(attempt_id, owner_id, failed, reason)
    stats: dict[str, Any] = {"points": len(points)}
    if len(matching.thin(points)) < 2:
        return _finish(attempt_id, owner_id, failed, MapMatch.Reason.NO_POINTS, stats=stats)
    inside = _inside()
    if not any(inside(p[0], p[1]) for p in points):
        return _finish(attempt_id, owner_id, failed, MapMatch.Reason.OUTSIDE_COVERAGE, stats=stats)
    try:
        result = matching.match(points, trace, inside=inside)
    except providers.Unavailable:
        return _finish(attempt_id, owner_id, failed, MapMatch.Reason.UNAVAILABLE, stats=stats)
    stats.update(
        thinned=result.points,
        matched_points=result.matched_points,
        requests=result.requests,
        windows=result.windows,
        gaps=len(result.gaps),
        seconds=round(time.monotonic() - started, 2),
    )
    if not result.matched or len(result.line) < 2:
        return _finish(attempt_id, owner_id, failed, MapMatch.Reason.NO_MATCH, stats=stats)
    provenance = providers.valhalla_provenance().as_dict()
    with rls_context(owner_id):
        leg = Leg.objects.select_related("trip").get(pk=leg.pk)
        if leg.current_route_id != attempt.source_route_id:
            reason = MapMatch.Reason.SUPERSEDED
        else:
            try:
                route = save_route_version(
                    user,
                    leg,
                    coordinates=result.line,
                    waypoints=[result.line[0], result.line[-1]],
                    kind=Route.Kind.MAP_MATCHED,
                    provenance=provenance,
                    produced_at=timezone.now(),
                    note=NOTE,
                    sources=[
                        {
                            "source": "history",
                            "engine": provenance["engine"],
                            "points": len(points),
                            "thinned": result.points,
                            "matched_points": result.matched_points,
                            "windows": result.windows,
                            "verified": True,
                            "gaps": [gap.as_dict() for gap in result.gaps],
                        }
                    ],
                    source_time_range=DateTimeTZRange(leg.start_utc, leg.end_utc, "[]"),
                    in_app=attempt.trigger == MapMatch.Trigger.MANUAL,
                )
            except TripError:
                reason = MapMatch.Reason.NOT_ELIGIBLE
            else:
                MapMatch.objects.filter(pk=attempt_id).update(
                    status=MapMatch.Status.MATCHED,
                    route=route,
                    stats=stats,
                    finished_at=timezone.now(),
                )
                return {"status": MapMatch.Status.MATCHED, "route_id": route.pk, **stats}
    return _finish(attempt_id, owner_id, failed, reason, stats=stats)
