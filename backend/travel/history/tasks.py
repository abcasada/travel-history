from procrastinate.contrib.django import app


@app.task(name="history.process_upload", queue="imports", retry=2)
def process_upload(upload_id: str, owner_id: int) -> None:
    """Archive an uploaded file and import it (serialized per user via a lock at defer time)."""
    from .uploads import process_upload as run

    run(upload_id, owner_id)


@app.task(name="history.refresh_coverage", queue="maintenance", retry=2)
def refresh_coverage(owner_id: int, batch_id: int) -> dict:
    """Recompute daily coverage for the days an import touched (D-140)."""
    from dataclasses import asdict

    from .coverage import refresh_after_import

    return asdict(refresh_after_import(owner_id, batch_id))


@app.task(name="history.refresh_coverage_range", queue="maintenance", retry=2)
def refresh_coverage_range(owner_id: int, first: str | None, last: str | None) -> dict:
    """Recompute daily coverage for days whose zone a home-period change can move (D-160)."""
    import datetime as dt
    from dataclasses import asdict

    from .coverage import refresh_range

    return asdict(
        refresh_range(
            owner_id,
            dt.date.fromisoformat(first) if first else None,
            dt.date.fromisoformat(last) if last else None,
        )
    )


@app.task(name="history.detect_homes", queue="maintenance", retry=1)
def detect_homes(owner_id: int) -> dict:
    """Home-period suggestions for one user (after an import, or on request; D-160)."""
    from travel.core.rls import rls_context

    from .home_periods import run

    with rls_context(owner_id):
        return run(owner_id)


def queue_home_detection(owner_id: int) -> bool:
    """Queue a detection run for the user unless one is already waiting."""
    from django.db import transaction
    from procrastinate.exceptions import AlreadyEnqueued

    try:
        # A savepoint: the refused insert must not abort the caller's transaction.
        with transaction.atomic():
            detect_homes.configure(queueing_lock=f"detect-homes-{owner_id}").defer(
                owner_id=owner_id
            )
    except AlreadyEnqueued:
        return False
    return True


@app.task(name="history.detect_trips", queue="maintenance", retry=1)
def detect_trips(owner_id: int, first: str | None = None, last: str | None = None) -> dict:
    """Trip detection for one user over the days `first`..`last` (an open end: to the data's
    edge; neither: everything). Queued after imports and home-period changes (D-200); runs
    for one user at a time (the `lock`), each run idempotent."""
    import datetime as dt

    from travel.core.rls import rls_context
    from travel.trips.detected import run

    with rls_context(owner_id):
        return run(
            owner_id,
            dt.date.fromisoformat(first) if first else None,
            dt.date.fromisoformat(last) if last else None,
        )


def queue_trip_detection(owner_id: int, first=None, last=None) -> None:
    """Queue a detection run for the user over a range of days (dates or None)."""
    detect_trips.configure(lock=f"detect-trips-{owner_id}").defer(
        owner_id=owner_id,
        first=first.isoformat() if first else None,
        last=last.isoformat() if last else None,
    )


def batch_days(owner_id: int, batch_id: int):
    """The UTC days an import added points or segments to, or None (an identical re-import
    adds nothing, so nothing needs detecting again)."""
    from django.db import connection

    from travel.core.rls import rls_context

    with rls_context(owner_id), connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT least(p.lo, s.lo), greatest(p.hi, s.hi)
              FROM (SELECT min(ts) AS lo, max(ts) AS hi FROM history_locationpoint
                     WHERE owner_id = %(o)s AND import_batch_id = %(b)s) p,
                   (SELECT min(start_utc) AS lo, max(end_utc) AS hi
                      FROM history_timelinesegment
                     WHERE owner_id = %(o)s AND import_batch_id = %(b)s) s
            """,
            {"o": owner_id, "b": batch_id},
        )
        lo, hi = cursor.fetchone()
    if lo is None:
        return None
    import datetime as dt

    return lo.astimezone(dt.UTC).date(), hi.astimezone(dt.UTC).date()
