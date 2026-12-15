"""Give imported trips' drive and bus legs their first route, once (item 48, D-520):

    ./dev manage route_legs [--apply] [--user ID ...] [--trip ID ...] [--since DATE]
                            [--until DATE] [--limit N] [--delay SECONDS] [--hosted]

A dry run by default: it lists the legs it would route and why others are skipped. `--apply`
routes them one by one through the routing service and saves each as version 1 of kind
`routed`. Legs with any saved route are never touched (rule 5); running it again carries on
where a stopped run left off. Self-hosted Valhalla only unless `--hosted`
(travel.trips.route_backfill)."""

import datetime as dt

from django.core.management.base import BaseCommand, CommandError

from travel.accounts.models import Role
from travel.core import jobs
from travel.trips import route_backfill


def _date(value: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except ValueError as error:
        raise CommandError(f"not a date (YYYY-MM-DD): {value}") from error


class Command(BaseCommand):
    help = "Route drive and bus legs that have no saved route (dry run unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="route and save (default: list)")
        parser.add_argument("--user", type=int, action="append", default=[], help="trip owner id")
        parser.add_argument("--trip", type=int, action="append", default=[], help="trip id")
        parser.add_argument("--since", type=_date, help="trips starting on or after (YYYY-MM-DD)")
        parser.add_argument("--until", type=_date, help="trips starting on or before")
        parser.add_argument("--limit", type=int, help="at most this many legs")
        parser.add_argument(
            "--delay", type=float, default=1.0, help="seconds between routing requests (1)"
        )
        parser.add_argument(
            "--hosted",
            action="store_true",
            help="allow the hosted fallback providers outside Valhalla's coverage",
        )

    def handle(self, *_args, **options):
        ids = jobs.user_ids([r.value for r in Role])
        if options["user"]:
            unknown = set(options["user"]) - set(ids)
            if unknown:
                raise CommandError(f"no active account with id {sorted(unknown)}")
            ids = options["user"]
        if options["limit"] is not None and options["limit"] < 1:
            raise CommandError("--limit must be at least 1")
        filters = route_backfill.Filters(
            trips=options["trip"], since=options["since"], until=options["until"]
        )
        try:
            report = route_backfill.run(
                ids,
                filters,
                apply=options["apply"],
                hosted=options["hosted"],
                limit=options["limit"],
                delay=max(0.0, options["delay"]),
                log=self.stdout.write,
            )
        except KeyboardInterrupt:
            self.stdout.write("stopped; run the command again to carry on")
            return
        for key, value in sorted(report.counts.items()):
            self.stdout.write(f"{key}: {value}")
        for leg_id, reason in report.failures:
            self.stdout.write(f"failed: leg {leg_id}: {reason}")
        if report.stopped:
            self.stdout.write(report.stopped)
        if not options["apply"]:
            self.stdout.write("dry run: nothing saved; add --apply to route these legs")
