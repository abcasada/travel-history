"""Recompute territory statistics (item 28, D-180), as each account under row-level security,
like the nightly `territory_stats` job. Only trips whose inputs changed, unless `--full`.

./dev manage rebuild_territories               # every Admin and Member, stale trips
./dev manage rebuild_territories --full        # every trip (after changing the rules)
./dev manage rebuild_territories --user 7      # one account
"""

import time
from functools import partial

from django.core.management.base import BaseCommand

from travel.core import jobs
from travel.core.rls import rls_context
from travel.stats.territories import refresh_owner


class Command(BaseCommand):
    help = "Recompute the territories visited (countries, states, counties) of every trip."

    def add_arguments(self, parser):
        parser.add_argument("--full", action="store_true", help="every trip, not only stale ones")
        parser.add_argument("--user", type=int, help="only this account id")

    def handle(self, *_args, full, user, **_options):
        started = time.monotonic()
        if user is not None:
            with rls_context(user):
                result = refresh_owner(user, force=full)
            self.stdout.write(
                f"user {user}: {result.recomputed} of {result.trips} trips recomputed, "
                f"{result.rows} rows"
                + (" (no territories: run load_boundaries)" if result.boundaries_missing else "")
            )
        else:
            job = jobs.REGISTRY["territory_stats"]
            summary = jobs.run_per_user(job.name, partial(refresh_owner, force=full), job.roles)
            self.stdout.write(
                f"{summary.users} users, {summary.succeeded} ok, {summary.failed} failed"
                + (" (skipped: another run holds the lock)" if summary.skipped else "")
            )
        self.stdout.write(f"in {time.monotonic() - started:.1f} s")
