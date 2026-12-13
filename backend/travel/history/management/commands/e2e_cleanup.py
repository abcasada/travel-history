"""Remove what `./dev e2e` leaves behind (audit finding #8; F-11, D-110). Runs as the owner role
(no RLS), in the dev or lane database the e2e ran against:
    ./dev manage e2e_cleanup <sha256 of e2e/fixtures/timeline-synthetic.json>

- Duplicate import batches of the synthetic Timeline fixture: each run uploads it again, and
  after the first run the upload is recorded as a "duplicate" batch with no data of its own.
  Only duplicates of the file with the given checksum go, so real imports can never match.
- Rejected trip candidates inside the fixture's own time span, for the account that imported
  it: the review step (item 19) rejects a candidate detected from the SYNTHETIC trips fixture,
  and a remembered rejection would stop the next run from seeing it again. Only rejections in
  the span of a batch made from the given checksum go, so real history is never touched.
- The trip-spreadsheet step's leftovers (travel.core.devcopy.remove_e2e_leftovers): its
  SYNTHETIC trip-sheet batches (parsed tabs and key links included), the persons named
  "E2E …", the places named "E2E …" that no stop or leg uses, the revoked tokens named
  "E2E …" with the points they posted, and the tags `e2e` and `e2e-bulk-…`. Raw files are
  never deleted. Not removed (the next run reuses them): the first upload of each Timeline
  fixture and what history and detection derived from it (its places and suggested home)."""

import re

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from travel.core import devcopy
from travel.history import rawstore
from travel.history.models import ImportBatch


class Command(BaseCommand):
    help = "Delete what the e2e smoke test leaves behind (synthetic rows only)."

    def add_arguments(self, parser):
        parser.add_argument("sha256")

    def handle(self, *_args, sha256: str, **_options):
        if not re.fullmatch(r"[0-9a-f]{64}", sha256):
            raise CommandError("expected a lower-case hex sha256")
        # The checksum and the duplicate status scope this.
        deleted, _ = ImportBatch.objects.filter(
            raw_file__sha256=sha256, status=ImportBatch.Status.DUPLICATE
        ).delete()
        self.stdout.write(f"e2e cleanup: removed {deleted} duplicate import batch(es)")
        with connection.cursor() as cursor:
            cursor.execute(
                """
                DELETE FROM trips_rejectedcandidate r
                 USING (SELECT b.owner_id, min(s.start_utc) AS lo, max(s.end_utc) AS hi
                          FROM history_importbatch b
                          JOIN history_rawfile f ON f.id = b.raw_file_id
                          JOIN history_timelinesegment s ON s.import_batch_id = b.id
                         WHERE f.sha256 = %s
                         GROUP BY b.owner_id) span
                 WHERE r.owner_id = span.owner_id
                   AND r.time_range <@ tstzrange(span.lo, span.hi, '[]')
                """,
                [sha256],
            )
            rejected = cursor.rowcount
        self.stdout.write(f"e2e cleanup: removed {rejected} rejected candidate(s) in the fixture")
        try:
            report = devcopy.remove_e2e_leftovers(rawstore.raw_root())
        except devcopy.Refused as exc:
            raise CommandError(f"refused: {exc}") from exc
        removed = ", ".join(f"{table} {n}" for table, n in sorted(report.removed.items()))
        self.stdout.write(f"e2e cleanup: removed {removed or 'no other e2e rows'}")
