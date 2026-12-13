"""Worker tasks for request access (work-order item 36). Arguments are ids only: the job table
keeps no names or addresses."""

from procrastinate.contrib.django import app


@app.task(name="accounts.process_access_request", queue="notifications")
def process_access_request(
    request_id: int, allowlisted_by: int | None = None, invited_by: int | None = None
) -> str:
    """Approve an invited request as the Admin who made the invite, an allowlisted address as
    the Admin who listed it, or tell the Admins."""
    from .access import process_new

    return process_new(request_id, allowlisted_by, invited_by)


@app.task(name="accounts.send_approval_email", queue="notifications")
def send_approval_email(request_id: int, admin_id: int) -> bool:
    """Tell an approved person how to sign in (read as the deciding Admin)."""
    from .access import send_approval

    return send_approval(request_id, admin_id)


@app.task(name="accounts.send_test_push", queue="notifications")
def send_test_push(user_id: int) -> bool:
    """The account menu's "Send a test" (item 37): a push to the account's own browsers."""
    from travel.core.rls import rls_context

    from .notify import Message
    from .webpush import WebPushChannel

    message = Message(
        subject="Travel History: notifications work on this device",
        body="",
        path="/app/",
    )
    with rls_context(user_id):
        return WebPushChannel().send(user_id, message)
