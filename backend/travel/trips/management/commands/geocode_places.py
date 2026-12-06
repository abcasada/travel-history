"""Fill places' territory codes and missing names from offline reverse geocoding (item 14a-2,
D-170):

    ./dev manage geocode_places [--redo] [--user <id>]

Run once after `load_boundaries` (and again with `--redo` after loading newer boundaries).
Each account's places are done as that account, BATCH places per transaction. Idempotent:
without `--redo` only places never geocoded are visited. A name is only ever added to a place
without one, never changed (rule 7), and places a trip spreadsheet's stops use keep the
sheet's (empty) name."""

import time

from django.core.management.base import BaseCommand, CommandError

from travel.accounts.models import Role
from travel.core import jobs
from travel.core.rls import rls_context
from travel.trips import geocode
from travel.trips.models import Place

BATCH = 200


class Command(BaseCommand):
    help = "Fill places' country/region/county codes and missing names offline."

    def add_arguments(self, parser):
        parser.add_argument("--redo", action="store_true", help="also places done before")
        parser.add_argument("--user", type=int, help="account id (default: every account)")

    def handle(self, *_args, redo, user, **_options):
        ids = jobs.user_ids([r.value for r in Role])
        if user is not None:
            if user not in ids:
                raise CommandError("no active account with that id")
            ids = [user]
        for user_id in ids:
            started = time.monotonic()
            done = named = 0
            last = 0
            while True:
                with rls_context(user_id):
                    rows = Place.objects.filter(owner_id=user_id, pk__gt=last)
                    if not redo:
                        rows = rows.filter(geocoded_at__isnull=True)
                    batch = list(rows.order_by("pk")[:BATCH])
                    for place in batch:
                        unnamed = not place.name.strip()
                        geocode.apply_reverse(place, name=unnamed and not geocode.from_sheet(place))
                        place.save(update_fields=geocode.GEOCODE_FIELDS)
                        named += unnamed and bool(place.name)
                if not batch:
                    break
                done += len(batch)
                last = batch[-1].pk
            self.stdout.write(
                f"user {user_id}: {done} places, {named} named, "
                f"{time.monotonic() - started:.1f} s"
            )
