from procrastinate.contrib.django import app


@app.task(name="trips.map_match_leg", queue="maintenance", lock="map-matching")
def map_match_leg(attempt_id: int, owner_id: int) -> dict:
    """Match one drive leg to roads (routing.md §13.3, D-270). The lock runs one match at a
    time across the server, which bounds Valhalla's memory (its Meili cache)."""
    from .map_matching import run

    return run(attempt_id, owner_id)


@app.task(name="trips.notify_transfer_offer", queue="notifications")
def notify_transfer_offer(batch: str, to_user: int) -> bool:
    """Tell the recipient of a transfer offer (item 35, D-360), as them: ids only in the job."""
    from .transfers import notify_recipient

    return notify_recipient(batch, to_user)
