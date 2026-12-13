"""Upload-token scopes (work-order item 44b, D-390).

`UploadToken.scope` (a single value, always `photos`) becomes `scopes`, a set: `photos` (every
token) and `trips_read` (the companion's trip picker, trips migration 0016). A token's scopes are
part of its identity, fixed when it is made, like its hash.

Tokens made before this migration keep `photos` only: widening what a paired phone can read is
the account holder's act, so they get the trip list by adding the device again (D-390). New
tokens get both.

`app.upload_token_has_scope(s)`: the request's own token is live and has the scope.
"""

import django.contrib.postgres.fields
from django.db import migrations, models

import travel.accounts.models


def _existing_tokens_scopes() -> list[str]:
    return ["photos"]


FORWARD = r"""
CREATE OR REPLACE FUNCTION app.guard_upload_token_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.user_id IS DISTINCT FROM OLD.user_id
     OR NEW.token_hash IS DISTINCT FROM OLD.token_hash
     OR NEW.token_prefix IS DISTINCT FROM OLD.token_prefix
     OR NEW.scopes IS DISTINCT FROM OLD.scopes
     OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
    RAISE EXCEPTION 'an upload token''s identity is fixed' USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.revoked_at IS NOT NULL AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at THEN
    RAISE EXCEPTION 'a revoked upload token stays revoked' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;

-- The request's own token (app.upload_token_id) is live and was given this scope.
CREATE FUNCTION app.upload_token_has_scope(s text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT app.is_family() AND EXISTS (
    SELECT 1 FROM accounts_uploadtoken
     WHERE id = app.upload_token() AND user_id = app.user_id() AND revoked_at IS NULL
       AND s = ANY (scopes))
$$;
"""

REVERSE = r"""
DROP FUNCTION IF EXISTS app.upload_token_has_scope(text);
CREATE OR REPLACE FUNCTION app.guard_upload_token_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.user_id IS DISTINCT FROM OLD.user_id
     OR NEW.token_hash IS DISTINCT FROM OLD.token_hash
     OR NEW.token_prefix IS DISTINCT FROM OLD.token_prefix
     OR NEW.scope IS DISTINCT FROM OLD.scope
     OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
    RAISE EXCEPTION 'an upload token''s identity is fixed' USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.revoked_at IS NOT NULL AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at THEN
    RAISE EXCEPTION 'a revoked upload token stays revoked' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
"""


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0008_invites_and_push"),
    ]

    operations = [
        # Existing rows get `photos` only (re-pair for the trip list).
        migrations.AddField(
            model_name="uploadtoken",
            name="scopes",
            field=django.contrib.postgres.fields.ArrayField(
                base_field=models.CharField(
                    choices=[("photos", "Photo uploads"), ("trips_read", "Trip list for the picker")],
                    max_length=16,
                ),
                default=_existing_tokens_scopes,
                size=None,
            ),
        ),
        migrations.AlterField(
            model_name="uploadtoken",
            name="scopes",
            field=django.contrib.postgres.fields.ArrayField(
                base_field=models.CharField(
                    choices=[("photos", "Photo uploads"), ("trips_read", "Trip list for the picker")],
                    max_length=16,
                ),
                default=travel.accounts.models.default_upload_scopes,
                size=None,
            ),
        ),
        migrations.AddConstraint(
            model_name="uploadtoken",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("scopes__contains", ["photos"]),
                    ("scopes__contained_by", ["photos", "trips_read"]),
                ),
                name="uploadtoken_scopes_known",
            ),
        ),
        migrations.RunSQL(FORWARD, REVERSE),
        migrations.RemoveField(
            model_name="uploadtoken",
            name="scope",
        ),
    ]
