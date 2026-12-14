"""Python side of the public snapshot builder (permissions.md §6.5, D-420).

The builder itself is SQL owned by the owner role (`public` migration 0002); this module only
calls its entry points. Nothing here reads or writes a `public_*` table: `travel_app` has no
privilege on them.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from django.conf import settings
from django.db import connections, transaction

log = logging.getLogger(__name__)

QUEUE_BATCH = 25


def _scalar(sql: str, params: list[Any], using: str = "default") -> Any:
    with connections[using].cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchone()[0]


def rebuild(trip_id: int, using: str = "default") -> None:
    """Build (or withdraw) one trip's snapshot now, from the database's state."""
    _scalar("SELECT app.public_rebuild(%s)", [trip_id], using)


def unshare(trip_id: int, using: str = "default") -> bool:
    """Take the trip's public page down as its owner, whatever their role (N-3, D-450)."""
    return bool(_scalar("SELECT app.public_unshare(%s)", [trip_id], using))


def process_queue(using: str = "default", batch: int = QUEUE_BATCH) -> int:
    """Build every trip queued by the triggers, a batch per transaction. Returns how many."""
    total = 0
    while True:
        with transaction.atomic(using=using):
            done = _scalar("SELECT app.public_process_queue(%s)", [batch], using)
        total += done
        if done < batch:
            return total


def queue_stale(using: str = "default") -> int:
    """Queue snapshots built with another radius or builder version, failed builds and
    snapshots of trips no longer public, and build whenever any trip is still marked (its job
    may be lost, D-450): the hourly sweep."""
    return _scalar("SELECT app.public_queue_stale()", [], using)


def _json(value: Any) -> Any:
    # Django reads jsonb as text (its JSONField decodes it); a raw cursor gets the text.
    return json.loads(value) if isinstance(value, str) else value


def preview(trip_id: int, using: str = "default") -> dict | None:
    """What the trip's public page would show; only for those who may read its sharing
    settings (the function refuses anyone else). None for a trip that can't be shared."""
    return _json(_scalar("SELECT app.public_preview(%s)", [trip_id], using))


def status(trip_id: int, using: str = "default") -> dict | None:
    return _json(_scalar("SELECT app.public_status(%s)", [trip_id], using))


def set_public_photos(trip_id: int, media_ids: list[int], using: str = "default") -> int:
    return _scalar("SELECT app.set_public_photos(%s, %s::bigint[])", [trip_id, media_ids], using)


def sync_settings(radius_m: int | None = None, using: str = "default") -> int:
    """Write the privacy-zone radius into the database and queue every snapshot it changes.
    Needs the owner role (the settings row is the builder's alone): `migrate` calls it."""
    radius = settings.TRAVEL_PRIVACY_ZONE_RADIUS_M if radius_m is None else radius_m
    with connections[using].cursor() as cursor:
        cursor.execute(
            "INSERT INTO public_publicsettings (id, radius_m, updated_at) VALUES (1, %s, now()) "
            "ON CONFLICT (id) DO UPDATE SET radius_m = EXCLUDED.radius_m, updated_at = now() "
            "WHERE public_publicsettings.radius_m <> EXCLUDED.radius_m",
            [radius],
        )
        cursor.execute("SELECT app.public_queue_stale()")
        return cursor.fetchone()[0]


def sync_after_migrate(sender, using: str = "default", **kwargs) -> None:  # noqa: ARG001
    with connections[using].cursor() as cursor:
        cursor.execute(
            "SELECT to_regclass('public_publicsettings') IS NOT NULL "
            "AND to_regprocedure('app.public_queue_stale()') IS NOT NULL"
        )
        if not cursor.fetchone()[0]:
            return  # a partial migrate, before public 0002
    queued = sync_settings(using=using)
    if queued:
        log.info("public snapshots queued for a rebuild: %s", queued)
