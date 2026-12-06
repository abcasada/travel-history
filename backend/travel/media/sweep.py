"""The nightly photo sweep (job `photo_sweep`, travel/core/jobs.py; D-220).

Runs once per user as that user (D-87), over the trips they own (an owner sees every photo on
their trips, whoever added it):

- files in a trip's folder that no photo row references, older than an hour (an upload being
  processed writes its files just before its row), are deleted: nothing points at them;
- photo rows whose files are missing are reported (logged by row id and counted), never
  deleted, and no file a row references is ever touched;
- the user's stalled uploads are failed and their part files deleted (`uploads.drop_stale`).

Deleting a photo deletes its files, and deleting a trip its folder (signals.py), once the
transaction commits; the sweep catches what a crash in between left behind.
"""

from __future__ import annotations

import datetime as dt
import logging

from django.utils import timezone

from travel.trips.models import Trip

from . import store, uploads
from .models import Media

log = logging.getLogger(__name__)

GRACE = dt.timedelta(hours=1)


def sweep_owner(user_id: int) -> dict[str, int]:
    summary = {"orphan_files_deleted": 0, "rows_missing_files": 0, "stalled_uploads": 0}
    summary["stalled_uploads"] = uploads.drop_stale(user_id)
    cutoff = (timezone.now() - GRACE).timestamp()
    for trip_id in Trip.objects.filter(owner_id=user_id).values_list("pk", flat=True):
        rows = Media.objects.filter(trip_id=trip_id, source=Media.Source.LOCAL).values_list(
            "pk", "display_path", "thumb_path"
        )
        referenced: set[str] = set()
        for pk, display, thumb in rows:
            paths = [p for p in (display, thumb) if p]
            referenced.update(paths)
            if any((f := store.resolve(p)) is None or not f.is_file() for p in paths):
                summary["rows_missing_files"] += 1
                log.warning("photo_sweep: photo %s has a missing file", pk)
        folder = store.trip_dir(trip_id)
        if not folder.is_dir():
            continue
        for entry in folder.iterdir():
            if f"{trip_id}/{entry.name}" in referenced or not entry.is_file():
                continue
            if entry.stat().st_mtime < cutoff:
                entry.unlink(missing_ok=True)
                summary["orphan_files_deleted"] += 1
    if any(summary.values()):
        log.info("photo_sweep for user %s: %s", user_id, summary)
    return summary
