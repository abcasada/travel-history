"""The self-hosted basemap's helpers for `./dev basemap` (item 46c, D-480; docs/basemap.md).

    manage.py basemap guard [--max-mb N] [--allow-large] [--free-bytes B]   # dry-run text on stdin
    manage.py basemap assets                  # fonts and sprites (pinned download, once)
    manage.py basemap record <region|world> --name kansas --build 20261213 --source URL
    manage.py basemap status                  # what is installed and whether it is on

The extract itself runs in the pinned `pmtiles` container (scripts/basemap.sh); nothing here
downloads a tile.
"""

import sys

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from travel.geo import basemap


class Command(BaseCommand):
    help = "Size guard, assets, records and status for the self-hosted basemap."

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="action", required=True)
        guard = sub.add_parser("guard", help="check `pmtiles extract --dry-run` output on stdin")
        guard.add_argument("--max-mb", type=int, default=basemap.DEFAULT_MAX_BYTES // 1000**2)
        guard.add_argument("--allow-large", action="store_true")
        guard.add_argument("--free-bytes", type=int)
        sub.add_parser("assets", help="download the pinned fonts and sprites if missing")
        record = sub.add_parser("record", help="verify an installed archive and write its record")
        record.add_argument("slot", choices=basemap.SLOTS)
        record.add_argument("--name", required=True)
        record.add_argument("--build", default="")
        record.add_argument("--source", default="")
        sub.add_parser("status", help="installed archives, assets and the setting")

    def handle(self, *_args, action, **options):
        try:
            getattr(self, f"do_{action}")(**options)
        except basemap.GuardError as exc:
            self.stderr.write(self.style.ERROR(f"refused: {exc}"))
            sys.exit(3)
        except basemap.BasemapError as exc:
            raise CommandError(str(exc)) from exc

    def do_guard(self, *, max_mb, allow_large, free_bytes, **_options):
        estimate = basemap.parse_extract_size(sys.stdin.read())
        self.stdout.write(f"{estimate}")
        basemap.check_size(
            estimate,
            max_bytes=max_mb * 1000**2,
            allow_large=allow_large,
            free_bytes=free_bytes,
        )

    def do_assets(self, **_options):
        count = basemap.fetch_assets()
        self.stdout.write(
            f"{count} basemap asset files installed" if count else "basemap assets already there"
        )

    def do_record(self, *, slot, name, build, source, **_options):
        record = basemap.write_record(slot, name=name, build=build, source=source)
        self.stdout.write(
            f"{slot}: {name}, build {build or '?'}, zoom {record['minzoom']}-{record['maxzoom']}, "
            f"{basemap.human(record['bytes'])}"
        )

    def do_status(self, **_options):
        out = self.stdout.write
        out(f"directory: {basemap.base_dir()}")
        out(f"TRAVEL_BASEMAP: {'on' if settings.BASEMAP_SELF_HOSTED else 'off'}")
        out(f"fallback outside the extract: {settings.BASEMAP_FALLBACK}")
        out(f"public trip pages: {'on' if settings.BASEMAP_PUBLIC else 'off'}")
        for slot in basemap.SLOTS:
            found = basemap.archive(slot)
            if found is None:
                out(f"{slot}: not installed")
                continue
            h = found.header
            west, south, east, north = h.bounds
            out(
                f"{slot}: {found.name}, build {found.build or '?'}, zoom {h.min_zoom}-"
                f"{h.max_zoom}, bounds {west:.2f},{south:.2f},{east:.2f},{north:.2f}, "
                f"{basemap.human(found.size)}"
            )
        out(f"assets: {'installed' if basemap.assets_ready() else 'missing (basemap assets)'}")
        out(f"in use by the map: {'yes' if basemap.info()['enabled'] else 'no'}")
