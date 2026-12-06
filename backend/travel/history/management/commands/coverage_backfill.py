"""Compute daily coverage rows for a date range (work-order item 12, tracking.md §9.3, D-140):

    ./dev manage coverage_backfill --from 2014-01-01 --to 2026-12-05 [--user <id>]

Every Admin and Member (or one of them) is visited; each run of CHUNK_DAYS days is its own
transaction acting as that user, so a years-long range never holds one long transaction, and
days outside the user's data are skipped. Idempotent: a day's rows are replaced. Holds the
`coverage_reports` job's run lock, so it never overlaps the nightly job."""

import datetime as dt
import time

from django.core.management.base import BaseCommand, CommandError

from travel.core import jobs
from travel.core.rls import rls_context
from travel.history import coverage

MAX_DAYS = 366 * 30


class Command(BaseCommand):
    help = "Compute daily coverage rows for a date range (all Admins and Members, or one user)."

    def add_arguments(self, parser):
        parser.add_argument("--from", dest="first", type=dt.date.fromisoformat, required=True)
        parser.add_argument("--to", dest="last", type=dt.date.fromisoformat, required=True)
        parser.add_argument("--user", type=int, help="account id (default: every user)")

    def handle(self, *_args, first, last, user, **_options):
        if last < first:
            raise CommandError("--to is before --from")
        if (last - first).days + 1 > MAX_DAYS:
            raise CommandError(f"at most {MAX_DAYS} days per run")
        with jobs.run_lock("coverage_reports") as acquired:
            if not acquired:
                raise CommandError("the coverage job is running; try again when it's done")
            ids = jobs.user_ids(jobs.REGISTRY["coverage_reports"].roles)
            if user is not None:
                if user not in ids:
                    raise CommandError("no active Admin or Member with that id")
                ids = [user]
            for user_id in ids:
                started = time.monotonic()
                days = rows = 0
                for lo, hi in coverage.iter_chunks(first, last, coverage.CHUNK_DAYS):
                    with rls_context(user_id):
                        result = coverage.compute_days(user_id, lo, hi)
                    days += result.days
                    rows += result.rows
                self.stdout.write(
                    f"user {user_id}: {days} days with data, {rows} rows, "
                    f"{time.monotonic() - started:.1f} s"
                )
