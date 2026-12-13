from procrastinate.contrib.django import app


# Deferred from SQL (public.public_defer_build, public migration 0002) whenever a change marks a
# public trip dirty, with the lock "public-snapshots": one build run at a time.
@app.task(name="public.build_snapshots", queue="maintenance")
def build_snapshots() -> int:
    """Build every queued public snapshot (permissions.md §6.5, D-420)."""
    from .builder import process_queue

    return process_queue()


@app.periodic(cron="13 * * * *", periodic_id="public-snapshots-sweep")
@app.task(name="public.sweep", queue="maintenance")
def sweep(timestamp: int) -> int:  # noqa: ARG001 (procrastinate passes the schedule time)
    """Hourly: queue snapshots built with another radius or builder version, failed builds and
    snapshots of trips that are no longer public; the build task they defer does the work."""
    from .builder import queue_stale

    return queue_stale()
