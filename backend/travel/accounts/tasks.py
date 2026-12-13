"""Worker tasks for request access (work-order item 36). Arguments are ids only: the job table
keeps no names or addresses."""

from procrastinate.contrib.django import app


@app.task(name="accounts.process_access_request", queue="notifications")
def process_access_request(request_id: int, allowlisted_by: int | None = None) -> str:
    """Approve an allowlisted address as the Admin who listed it, or tell the Admins."""
    from .access import process_new

    return process_new(request_id, allowlisted_by)


@app.task(name="accounts.send_approval_email", queue="notifications")
def send_approval_email(request_id: int, admin_id: int) -> bool:
    """Tell an approved person how to sign in (read as the deciding Admin)."""
    from .access import send_approval

    return send_approval(request_id, admin_id)
