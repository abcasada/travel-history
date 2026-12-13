"""The companion's upload token no longer reads trip rows (D-390's open note, D-410).

Media migration 0005 (D-290) opened `trips_trip` for SELECT to a live token on the trips its
account may add photos to, because the upload check needed the trip's photo limit. That
returned whole rows, `notes` included, at the SQL level (no endpoint showed them). The check
now asks one SECURITY DEFINER function for one number, and `trips_trip` is closed to the token
context like every other table (the restrictive `upload_token_scope` policy of media 0005's
`CLOSED`). The trip picker reads its four columns through the owner-owned view
`trips_companiontrip` (trips 0016), which never relied on this opening.

`app.upload_token_photo_limit(t)`: the trip's photo limit per contributor, for a request made
with a live upload token that has the `photos` scope and whose account may add photos to the
trip (`app.can_contribute`); NULL otherwise, and NULL to every other context (a browser
session reads the trip itself).
"""

from django.db import migrations

OUTSIDE = "(SELECT app.upload_token()) IS NULL"
LIVE = "(SELECT app.upload_token_live())"
COMMANDS = ("select", "insert", "update", "delete")

FORWARD = (
    "\n".join(f"DROP POLICY upload_token_scope_{c} ON trips_trip;" for c in COMMANDS)
    + f"""
CREATE POLICY upload_token_scope ON trips_trip AS RESTRICTIVE FOR ALL TO travel_app
  USING ({OUTSIDE}) WITH CHECK ({OUTSIDE});

CREATE FUNCTION app.upload_token_photo_limit(t bigint) RETURNS integer
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT tr.photo_limit_per_contributor FROM trips_trip tr
   WHERE tr.id = t AND app.upload_token() IS NOT NULL
     AND app.upload_token_has_scope('photos') AND app.can_contribute(t)
$$;
"""
)

REVERSE = f"""
DROP FUNCTION app.upload_token_photo_limit(bigint);
DROP POLICY upload_token_scope ON trips_trip;
CREATE POLICY upload_token_scope_select ON trips_trip AS RESTRICTIVE FOR SELECT TO travel_app
  USING ({OUTSIDE} OR ({LIVE} AND app.can_contribute(id)));
CREATE POLICY upload_token_scope_insert ON trips_trip AS RESTRICTIVE FOR INSERT TO travel_app
  WITH CHECK ({OUTSIDE});
CREATE POLICY upload_token_scope_update ON trips_trip AS RESTRICTIVE FOR UPDATE TO travel_app
  USING ({OUTSIDE}) WITH CHECK ({OUTSIDE});
CREATE POLICY upload_token_scope_delete ON trips_trip AS RESTRICTIVE FOR DELETE TO travel_app
  USING ({OUTSIDE});
"""


class Migration(migrations.Migration):
    dependencies = [
        ("trips", "0016_companion_trip"),
        ("media", "0005_photo_upload_origin"),
        ("core", "0005_purpose_follows_can_view_trip"),
    ]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
