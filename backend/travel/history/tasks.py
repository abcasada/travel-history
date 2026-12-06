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
