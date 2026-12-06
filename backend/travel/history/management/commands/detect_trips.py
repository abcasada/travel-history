"""Run trip detection now (trip-detection.md §11, work-order item 18, D-200):

    ./dev manage detect_trips [--user <id>] [--from 2014-01-01] [--to 2026-12-05]

Every Admin and Member (or one of them), each in their own transaction acting as that user,
over all their history or the given days. Idempotent: only unreviewed detected candidates are
rebuilt or removed; confirmed, locked and edited trips are at most flagged for review. Holds the
`trip_detection` job's run lock, so it never overlaps the nightly job."""

import datetime as dt
import json
import time

from django.core.management.base import BaseCommand, CommandError

from travel.core import jobs
from travel.core.rls import rls_context
from travel.trips import detected


class Command(BaseCommand):
    help = "Detect trip candidates from raw history (all Admins and Members, or one user)."

    def add_arguments(self, parser):
        parser.add_argument("--from", dest="first", type=dt.date.fromisoformat)
        parser.add_argument("--to", dest="last", type=dt.date.fromisoformat)
        parser.add_argument("--user", type=int, help="account id (default: every user)")

    def handle(self, *_args, first, last, user, **_options):
        if first and last and last < first:
            raise CommandError("--to is before --from")
        with jobs.run_lock("trip_detection") as acquired:
            if not acquired:
                raise CommandError("the trip detection job is running; try again when it's done")
            ids = jobs.user_ids(jobs.REGISTRY["trip_detection"].roles)
            if user is not None:
                if user not in ids:
                    raise CommandError("no active Admin or Member with that id")
                ids = [user]
            for user_id in ids:
                started = time.monotonic()
                with rls_context(user_id):
                    summary = detected.run(user_id, first, last)
                counts = {k: v for k, v in summary.items() if v}
                self.stdout.write(
                    f"user {user_id}: {json.dumps(counts)} in {time.monotonic() - started:.1f} s"
                )
