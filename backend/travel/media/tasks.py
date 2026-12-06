from procrastinate.contrib.django import app


@app.task(name="media.process_photo", queue="imports")
def process_photo(upload_id: str, owner_id: int) -> None:
    """Re-encode an uploaded photo (D-220). Deferred with the `photo-processing` lock, so one
    photo decodes at a time. No retry: a decoder failure would only fail again."""
    from .uploads import process_photo as run

    run(upload_id, owner_id)
