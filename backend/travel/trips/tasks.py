from procrastinate.contrib.django import app


@app.task(name="trips.map_match_leg", queue="maintenance", lock="map-matching")
def map_match_leg(attempt_id: int, owner_id: int) -> dict:
    """Match one drive leg to roads (routing.md §13.3, D-270). The lock runs one match at a
    time across the server, which bounds Valhalla's memory (its Meili cache)."""
    from .map_matching import run

    return run(attempt_id, owner_id)
