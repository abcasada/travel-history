"""Row-level security context (PLAN.md §6.1).

Every database access by the runtime role happens inside a transaction that has set
`app.user_id` (and optionally a narrow system context `app.ctx`) with `set_config(..., true)`,
i.e. transaction-local: nothing leaks to the next request on a pooled connection, and code that
forgets to set a context sees nothing (policies fail closed).
"""

from collections.abc import Iterator
from contextlib import contextmanager

from django.db import connections, transaction

# 'jobs': a periodic job listing the users it will visit (app.job_user_ids, core migration 0003);
# no policy grants it any rows. 'detection': trip detection writing as the user; it grants
# nothing either, and guard triggers refuse its writes to confirmed, locked or edited trips
# (trips migration 0010, D-200). 'upload': the companion's upload token looked up by its hash
# (accounts migration 0006, D-290). There is no 'transfer' context: transfers run in SECURITY
# DEFINER functions (D-360), and core migration 0004 took its guard exemptions away (D-410).
SYSTEM_CONTEXTS = frozenset({"", "auth", "detection", "ingest", "jobs", "public_form", "upload"})


def set_context(
    user_id: int | None, ctx: str = "", using: str = "default", *, upload_token: int | None = None
) -> None:
    """`upload_token`: the request is the companion's upload token acting for `user_id` (D-290);
    row-level security then shows it only its own uploads (media migration 0005). Every call
    sets all three values, so a context never inherits a token from an earlier one."""
    if ctx not in SYSTEM_CONTEXTS:
        raise ValueError(f"unknown RLS system context {ctx!r}")
    if upload_token is not None and (user_id is None or ctx):
        raise ValueError("an upload token acts for a user, in no system context")
    conn = connections[using]
    if not conn.in_atomic_block:
        raise RuntimeError("RLS context must be set inside a transaction (transaction.atomic)")
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT set_config('app.user_id', %s, true), set_config('app.ctx', %s, true), "
            "set_config('app.upload_token_id', %s, true)",
            [
                "" if user_id is None else str(int(user_id)),
                ctx,
                "" if upload_token is None else str(int(upload_token)),
            ],
        )


def get_context(using: str = "default") -> tuple[int | None, str]:
    with connections[using].cursor() as cursor:
        cursor.execute("SELECT app.user_id(), app.ctx()")
        uid, ctx = cursor.fetchone()
    return uid, ctx


def get_upload_token(using: str = "default") -> int | None:
    with connections[using].cursor() as cursor:
        cursor.execute("SELECT app.upload_token()")
        return cursor.fetchone()[0]


@contextmanager
def rls_context(user_id: int | None, ctx: str = "", using: str = "default") -> Iterator[None]:
    """Run a block as `user_id` (worker jobs, management tasks acting for a user). Restores the
    previous context on exit when nested inside an outer transaction.

    Only a normal exit restores it explicitly: when the block raises, the atomic block rolls
    back (to its savepoint when nested), which undoes the `set_config` too. Restoring by hand
    there would run a statement in an aborted transaction and hide the original error."""
    with transaction.atomic(using=using):
        previous = get_context(using) if connections[using].in_atomic_block else (None, "")
        token = get_upload_token(using) if connections[using].in_atomic_block else None
        set_context(user_id, ctx, using)
        yield
        if connections[using].in_atomic_block and not connections[using].needs_rollback:
            set_context(*previous, using=using, upload_token=token)
