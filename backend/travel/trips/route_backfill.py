"""Route the imported trips' road legs once (work-order item 48, D-520): `./dev manage route_legs`.

Spreadsheet and hand-typed trips have drive and bus legs with a start and an end place but no
route. This finds those legs and gives each its first route through the normal routing service
(`travel.routing.services.propose_route`), saved as version 1 of kind `routed` exactly as the
trip page's "save the proposal" does. Rule 5: a leg that has any saved route version, current
or not, is never touched; only legs with none get one.

- Each leg is routed and saved as its editor (the trip owner, or the author of a contributed
  leg) under row-level security, after `policy.can_save_route_version` agrees.
- Self-hosted Valhalla only by default: legs outside its coverage are skipped, and a bulk run
  never sends a lifetime of trip end points to a hosted provider (rule 13's spirit, FOSSGIS's
  fair use). `hosted=True` allows the whole chain.
- One leg per transaction and nothing kept in between, so a stopped run is resumed by running
  it again. A pause between requests keeps it under the per-user routing limit.
- Only confirmed trips; flight, train, boat, walk and other legs are skipped.
"""

from __future__ import annotations

import datetime as dt
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from django.contrib.auth import get_user_model
from django.db.models import Exists, OuterRef, Q

from travel.core import policy
from travel.core.choices import TravelMode
from travel.core.ratelimit import RateLimited
from travel.core.rls import rls_context
from travel.routing import services as routing
from travel.routing.coverage import in_valhalla_coverage

from .models import Leg, Route, Trip
from .route_versions import save_route_version
from .services import TripError

# Car-profile road legs. "other" also takes a road route by hand (route_versions.ROAD_MODES),
# but nothing says an "other" leg was on roads, so the bulk run leaves it alone.
MODES = (TravelMode.DRIVE, TravelMode.BUS)
NOTE = "routed in bulk from the trip's places (route_legs)"
STOP_AFTER_UNAVAILABLE = 3  # consecutive "routing service down" answers end the run
UNAVAILABLE = "routing service unavailable"


@dataclass
class Filters:
    trips: list[int] = field(default_factory=list)
    since: dt.date | None = None
    until: dt.date | None = None


@dataclass
class Report:
    counts: Counter = field(default_factory=Counter)
    failures: list[tuple[int, str]] = field(default_factory=list)  # (leg id, reason)
    stopped: str = ""


def _legs(user_id: int, filters: Filters):
    """This user's unrouted road legs: core legs of trips they own, legs they contributed."""
    legs = (
        Leg.objects.filter(mode__in=MODES, trip__status=Trip.Status.CONFIRMED)
        .filter(
            Q(is_contribution=False, trip__owner_id=user_id)
            | Q(is_contribution=True, author_id=user_id)
        )
        .exclude(Exists(Route.objects.filter(leg=OuterRef("pk"))))
        .select_related("trip", "origin_stop__place", "destination_stop__place")
    )
    if filters.trips:
        legs = legs.filter(trip_id__in=filters.trips)
    if filters.since:
        legs = legs.filter(trip__start_date__gte=filters.since)
    if filters.until:
        legs = legs.filter(trip__start_date__lte=filters.until)
    return legs.order_by("trip__start_date", "trip_id", "sequence", "pk")


def _end_points(leg: Leg) -> list[tuple[float, float]] | None:
    ends = []
    for stop in (leg.origin_stop, leg.destination_stop):
        if stop is None or stop.place is None:
            return None
        ends.append((round(stop.place.point.x, 6), round(stop.place.point.y, 6)))
    return ends


def plan(user_id: int, filters: Filters, *, hosted: bool) -> tuple[list[tuple[int, list]], Counter]:
    """(leg id, waypoints) to route for this user, and why the others are skipped."""
    todo: list[tuple[int, list]] = []
    skipped: Counter = Counter()
    with rls_context(user_id):
        user = get_user_model().objects.get(pk=user_id)
        for leg in _legs(user_id, filters):
            if not policy.can_save_route_version(user, leg):
                skipped["not allowed to edit"] += 1
                continue
            ends = _end_points(leg)
            if ends is None:
                skipped["no start or end place"] += 1
            elif ends[0] == ends[1]:
                skipped["starts and ends at the same place"] += 1
            elif not hosted and not in_valhalla_coverage(ends):
                skipped["outside the self-hosted coverage"] += 1
            else:
                todo.append((leg.pk, ends))
    return todo, skipped


def _sources(proposal: dict) -> list[dict]:
    provenance = proposal["provenance"]
    return [
        {
            "source": "proposal",
            "engine": provenance["engine"],
            "engine_version": provenance.get("engine_version", ""),
            "data_date": provenance.get("data_date"),
            "verified": True,
            "points": len(proposal["routes"][0]["geometry"]["coordinates"]),
        }
    ]


def route_one(user_id: int, leg_id: int, waypoints: list, *, hosted: bool) -> str:
    """Route and save one leg as its editor. Returns "routed" or "already routed"; raises
    `routing.RoutingFailed`, `RateLimited` or `TripError`."""
    with rls_context(user_id):
        user = get_user_model().objects.get(pk=user_id)
        leg = Leg.objects.select_for_update(of=("self",)).select_related("trip").get(pk=leg_id)
        if Route.objects.filter(leg=leg).exists():
            return "already routed"  # someone saved one since the plan (rule 5)
        if not policy.can_save_route_version(user, leg):
            raise TripError(403, "not allowed to edit")
        proposal = routing.propose_route(user, waypoints, self_hosted_only=not hosted)
        provenance = proposal["provenance"]
        save_route_version(
            user,
            leg,
            coordinates=proposal["routes"][0]["geometry"]["coordinates"],
            waypoints=[list(w) for w in waypoints],
            kind=Route.Kind.ROUTED,
            provenance=provenance,
            produced_at=dt.datetime.fromisoformat(provenance["produced_at"]),
            note=NOTE,
            sources=_sources(proposal),
            in_app=False,
        )
    return "routed"


def run(
    user_ids: Iterable[int],
    filters: Filters,
    *,
    apply: bool,
    hosted: bool = False,
    limit: int | None = None,
    delay: float = 1.0,
    log: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
) -> Report:
    """Plan (and with `apply`, route) every matching leg. Must be called outside a transaction."""
    report = Report()
    remaining = limit
    for user_id in user_ids:
        todo, skipped = plan(user_id, filters, hosted=hosted)
        report.counts.update({f"skipped: {k}": v for k, v in skipped.items()})
        if remaining is not None:
            todo = todo[:remaining]
            remaining -= len(todo)
        if not apply:
            report.counts["would route"] += len(todo)
            log(f"user {user_id}: {len(todo)} legs to route, {sum(skipped.values())} skipped")
            for leg_id, _ in todo:
                log(f"  leg {leg_id}")
            continue
        down = 0
        for n, (leg_id, waypoints) in enumerate(todo, 1):
            if n > 1:
                sleep(delay)
            outcome = _attempt(user_id, leg_id, waypoints, hosted=hosted, sleep=sleep)
            report.counts[outcome if outcome in ("routed", "already routed") else "failed"] += 1
            if outcome not in ("routed", "already routed"):
                report.failures.append((leg_id, outcome))
            log(f"user {user_id}: leg {leg_id} ({n}/{len(todo)}): {outcome}")
            down = down + 1 if outcome == UNAVAILABLE else 0
            if down >= STOP_AFTER_UNAVAILABLE:
                report.stopped = (
                    "the routing service stopped answering; run the command again later "
                    "(legs routed so far are kept, the rest are picked up)"
                )
                return report
        if remaining == 0:
            break
    return report


def _attempt(user_id: int, leg_id: int, waypoints: list, *, hosted: bool, sleep) -> str:
    for _ in range(3):
        try:
            return route_one(user_id, leg_id, waypoints, hosted=hosted)
        except RateLimited as limited:
            sleep(max(1, limited.decision.retry_after or 1))
        except routing.RoutingFailed as error:
            return UNAVAILABLE if error.status == 503 else error.message
        except TripError as error:
            return error.message
        except Leg.DoesNotExist:
            return "leg deleted meanwhile"
    return "rate limited"
