"""Import uploads with the companion's upload token (work-order item 44c, D-430).

1. An upload session and the import batch its completion makes record the token that sent the
   file (`upload_token`; the session's `uploaded_via` is then `companion`). Only the token's own
   context can start one in its name: a browser or bearer request can't, and a token can't start
   one without it. A token's upload moves on only while the token is live; after a revocation it
   can still be aborted, never completed.
2. The token's row-level-security context (media migration 0005 closed every table to it): with
   a live token that has the `imports` scope it may start, send, complete, read and abort its own
   upload sessions (`history_uploadsession`), and insert and read the batches its own uploads
   make (`history_importbatch`: the completion creates one; the companion polls it for the
   result). Nothing else: no raw file, point, segment or other batch. The worker imports as the
   owner, exactly as for a browser upload.
3. The quota check needs the account's bytes in use (raw files plus open uploads), which the token
   can't read: `app.upload_token_import_bytes()` returns that one number to a live token with
   the scope, and NULL to every other context.
"""

import django.db.models.deletion
from django.db import migrations, models

OUTSIDE = "(SELECT app.upload_token()) IS NULL"
OWN = (
    "upload_token_id = (SELECT app.upload_token()) "
    "AND (SELECT app.upload_token_has_scope('imports'))"
)
ALLOWED = {
    "history_uploadsession": {"SELECT": OWN, "INSERT": OWN, "UPDATE": OWN, "DELETE": OWN},
    "history_importbatch": {"SELECT": OWN, "INSERT": OWN},
}
COMMANDS = ("SELECT", "INSERT", "UPDATE", "DELETE")


def _scoped(table: str, rules: dict[str, str]) -> str:
    """Media 0005's per-command openings, replacing the table's closed `upload_token_scope`."""
    statements = [f"DROP POLICY upload_token_scope ON {table};"]
    for command in COMMANDS:
        condition = f"{OUTSIDE} OR ({rules[command]})" if command in rules else OUTSIDE
        name = f"upload_token_scope_{command.lower()}"
        head = f"CREATE POLICY {name} ON {table} AS RESTRICTIVE FOR {command} TO travel_app"
        if command == "INSERT":
            statements.append(f"{head} WITH CHECK ({condition});")
        elif command == "UPDATE":
            statements.append(f"{head} USING ({condition}) WITH CHECK ({condition});")
        else:
            statements.append(f"{head} USING ({condition});")
    return "\n".join(statements)


def _closed(table: str) -> str:
    drops = "\n".join(
        f"DROP POLICY upload_token_scope_{command.lower()} ON {table};" for command in COMMANDS
    )
    return (
        f"{drops}\nCREATE POLICY upload_token_scope ON {table} AS RESTRICTIVE FOR ALL "
        f"TO travel_app USING ({OUTSIDE}) WITH CHECK ({OUTSIDE});"
    )


ORIGIN = r"""
CREATE POLICY token_origin_insert ON history_uploadsession AS RESTRICTIVE FOR INSERT
  TO travel_app WITH CHECK (upload_token_id IS NOT DISTINCT FROM app.upload_token());
CREATE POLICY token_origin_update ON history_uploadsession AS RESTRICTIVE FOR UPDATE
  TO travel_app USING (true)
  WITH CHECK (upload_token_id IS NULL OR status = 'aborted'
              OR app.upload_token_is_live(upload_token_id));
CREATE POLICY token_origin_insert ON history_importbatch AS RESTRICTIVE FOR INSERT
  TO travel_app WITH CHECK (upload_token_id IS NOT DISTINCT FROM app.upload_token());

CREATE FUNCTION app.upload_token_import_bytes() RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT coalesce((SELECT sum(compressed_size) FROM history_rawfile
                    WHERE owner_id = app.user_id()), 0)
       + coalesce((SELECT sum(total_size) FROM history_uploadsession
                    WHERE owner_id = app.user_id() AND status = 'open'), 0)
   WHERE app.upload_token() IS NOT NULL AND app.upload_token_has_scope('imports')
$$;
"""

ORIGIN_REVERSE = r"""
DROP FUNCTION app.upload_token_import_bytes();
DROP POLICY token_origin_insert ON history_importbatch;
DROP POLICY token_origin_update ON history_uploadsession;
DROP POLICY token_origin_insert ON history_uploadsession;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0010_upload_token_imports_scope"),
        ("history", "0016_home_period_write_policy"),
        # The closed `upload_token_scope` policies and the token functions.
        ("media", "0005_photo_upload_origin"),
    ]

    operations = [
        migrations.AddField(
            model_name="importbatch",
            name="upload_token",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="+",
                to="accounts.uploadtoken",
            ),
        ),
        migrations.AddField(
            model_name="uploadsession",
            name="upload_token",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="+",
                to="accounts.uploadtoken",
            ),
        ),
        migrations.AddConstraint(
            model_name="uploadsession",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("upload_token__isnull", True), ("uploaded_via", "companion"), _connector="OR"
                ),
                name="uploadsession_token_is_companion",
            ),
        ),
        migrations.RunSQL(
            "\n".join(_scoped(table, rules) for table, rules in sorted(ALLOWED.items())),
            "\n".join(_closed(table) for table in sorted(ALLOWED)),
        ),
        migrations.RunSQL(ORIGIN, ORIGIN_REVERSE),
    ]
