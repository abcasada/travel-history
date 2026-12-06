"""Rebuild the territories territory statistics count (item 28, D-180) from the loaded
boundaries. `load_boundaries` runs this at its end; run it alone after loading boundaries with
an older version. Runs as the owner role. The statistics recompute by themselves afterwards
(the nightly `territory_stats` job, or `./dev manage rebuild_territories`).

./dev manage build_territories
"""

import time

from django.core.management.base import BaseCommand

from travel.geo import territories


class Command(BaseCommand):
    help = "Derive countries, states/provinces and US counties (with indexed pieces) for stats."

    def handle(self, *_args, **_options):
        started = time.monotonic()
        counts = territories.build()
        listed = ", ".join(f"{n} {level}" for level, n in counts.items())
        self.stdout.write(
            self.style.SUCCESS(f"territories: {listed} in {time.monotonic() - started:.0f} s")
        )
