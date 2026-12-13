"""Every user-owned table is protected by row-level security, for every command, and policies
target only the runtime role. A new table fails these tests until it gets policies (or is added
to the exemption list with a reason)."""

import pytest
from django.db import connection

pytestmark = [pytest.mark.django_db, pytest.mark.as_owner]

# Tables without user data, or readable by design.
EXEMPT_PREFIXES = (
    "django_",  # migrations, content types, sessions (keyed by unguessable session keys)
    "auth_",  # unused contrib.auth permission tables
    "procrastinate_",  # job queue
    "geo_",  # public reference datasets, read-only to the app
    "public_",  # public snapshots: allowlisted, public by design
)
EXEMPT_TABLES = {"spatial_ref_sys", "core_ratelimitbucket"}

# Commands deliberately left without a policy (denied for travel_app).
DELIBERATELY_DENIED = {
    ("accounts_user", "DELETE"),  # accounts are deactivated, never deleted by the app
    ("accounts_auditlog", "UPDATE"),
    ("accounts_auditlog", "DELETE"),
    ("trips_route", "UPDATE"),  # frozen routes
    ("trips_routesimplified", "UPDATE"),
    ("trips_triptag", "UPDATE"),
    ("history_rawfile", "UPDATE"),  # immutable originals
    ("history_locationpoint", "UPDATE"),  # append-only
    ("accounts_uploadtoken", "DELETE"),  # revoked, never deleted (uploads keep a reference)
}

COMMANDS = {"SELECT", "INSERT", "UPDATE", "DELETE"}


def _tables():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT c.relname, c.relrowsecurity FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')"
        )
        return dict(cursor.fetchall())


def _protected():
    return {
        name: rls
        for name, rls in _tables().items()
        if name not in EXEMPT_TABLES and not name.startswith(EXEMPT_PREFIXES)
    }


def test_rls_is_enabled_on_every_user_table():
    missing = sorted(name for name, rls in _protected().items() if not rls)
    assert missing == []


# Restrictive policies only narrow what permissive ones grant; they grant nothing themselves.
PERMISSIVE = (
    "SELECT tablename, cmd FROM pg_policies WHERE schemaname = 'public' "
    "AND permissive = 'PERMISSIVE'"
)


def test_every_command_has_a_policy_unless_deliberately_denied():
    with connection.cursor() as cursor:
        cursor.execute(PERMISSIVE)
        covered: dict[str, set[str]] = {}
        for table, cmd in cursor.fetchall():
            covered.setdefault(table, set()).update(COMMANDS if cmd == "ALL" else {cmd})
    gaps = sorted(
        (table, cmd)
        for table in _protected()
        for cmd in COMMANDS - covered.get(table, set())
        if (table, cmd) not in DELIBERATELY_DENIED
    )
    assert gaps == []


def test_deliberate_denials_really_have_no_policy():
    with connection.cursor() as cursor:
        cursor.execute(PERMISSIVE)
        rows = cursor.fetchall()
    for table, cmd in DELIBERATELY_DENIED:
        assert (table, cmd) not in rows and (table, "ALL") not in rows


def test_policies_apply_only_to_the_runtime_role():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT DISTINCT unnest(roles)::text FROM pg_policies WHERE schemaname = 'public'"
        )
        roles = {row[0] for row in cursor.fetchall()}
    assert roles == {"travel_app"}


def test_tables_are_not_owned_by_runtime_roles_and_not_forced():
    """ENABLE (not FORCE) is deliberate: the owner role runs migrations and backups and must
    see everything; the runtime role never owns tables (PLAN.md D-23)."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relforcerowsecurity"
        )
        assert cursor.fetchall() == []


# The companion's upload-token context (media migration 0005, D-290): these tables open what an
# upload needs, command by command; every other table with row-level security is closed to it.
# trips_trip was open for SELECT until trips migration 0017 (D-410): the token now asks
# `app.upload_token_photo_limit` instead of reading trip rows.
UPLOAD_TOKEN_OPEN = {
    "accounts_user",
    "accounts_uploadtoken",
    "media_photoupload",
    "media_media",
    # Its own import uploads and their batches, with the `imports` scope (history 0017, D-430).
    "history_uploadsession",
    "history_importbatch",
}


def test_every_rls_table_is_closed_to_upload_tokens():
    """A new table fails here until its migration adds the restrictive policy (copy the
    statement `CLOSED` from media migration 0005)."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tablename, policyname, cmd, qual, with_check FROM pg_policies "
            "WHERE schemaname = 'public' AND permissive = 'RESTRICTIVE' "
            "AND policyname LIKE 'upload_token_scope%%'"
        )
        rows = cursor.fetchall()
    closed = {t for t, name, cmd, qual, check in rows if name == "upload_token_scope"}
    for _table, name, cmd, qual, check in rows:
        if name == "upload_token_scope":
            assert cmd == "ALL"
            assert qual == check == "(( SELECT app.upload_token() AS upload_token) IS NULL)"
    scoped: dict[str, set[str]] = {}
    for table, name, cmd, _qual, _check in rows:
        if name != "upload_token_scope":
            scoped.setdefault(table, set()).add(cmd)
    assert set(scoped) == UPLOAD_TOKEN_OPEN
    assert all(cmds == COMMANDS for cmds in scoped.values())
    rls_tables = {name for name, rls in _tables().items() if rls}
    assert rls_tables - UPLOAD_TOKEN_OPEN == closed
