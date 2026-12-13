"""The companion's trip picker (work-order item 44b, D-390): `trips_companiontrip`.

A view with a fixed column list (id, title, start and end dates) over the confirmed trips the
acting account may add photos to (`app.can_contribute`), and only for a request made with a live
upload token that has the `trips_read` scope (accounts migration 0009). Every other context reads
nothing from it, the browser included: the web app has its own trip list.

Like `accounts_userdirectory` (accounts migration 0003) the view is owned by the owner role, so it
reads `trips_trip` without its row policies; the WHERE clause is the whole rule, and
`security_barrier` keeps a caller's conditions from running before it. The app role may only
SELECT it (travel/core/db_privileges.py `APP_READABLE_VIEWS`; a plain view is otherwise
updatable through its owner's rights). Never add columns: places, people and notes stay out.
"""

from django.db import migrations

FORWARD = r"""
CREATE VIEW trips_companiontrip WITH (security_barrier = true) AS
  SELECT id, title, start_date, end_date
    FROM trips_trip
   WHERE status = 'confirmed'
     AND app.upload_token_has_scope('trips_read')
     AND app.can_contribute(id);
COMMENT ON VIEW trips_companiontrip IS
  'The companion''s trip picker (D-390): id, title and dates only. Never add columns.';
"""

REVERSE = "DROP VIEW IF EXISTS trips_companiontrip;"


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0009_upload_token_scopes"),
        ("trips", "0015_transfers"),
    ]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
