from procrastinate.contrib.django import app


@app.task(name="stats.refresh_territories", queue="maintenance", retry=2)
def refresh_territories(owner_id: int) -> dict:
    """Recompute the owner's stale trips' territories, as the owner (statistics API, D-180)."""
    from dataclasses import asdict

    from travel.core.rls import rls_context

    from .territories import refresh_owner

    with rls_context(owner_id):
        return asdict(refresh_owner(owner_id))


def request_refresh(owner_id: int) -> None:
    """Queue a refresh for this owner unless one is already waiting."""
    from django.db import transaction
    from procrastinate.exceptions import AlreadyEnqueued

    try:
        # A savepoint: the queueing lock's unique violation must not abort the request's
        # transaction.
        with transaction.atomic():
            refresh_territories.configure(queueing_lock=f"territories-{owner_id}").defer(
                owner_id=owner_id
            )
    except AlreadyEnqueued:
        pass
