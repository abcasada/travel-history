"""A purpose is readable through the trips that use it only where those trips are viewable by
`app.can_view_trip`, which leaves out another user's candidates (trips migration 0010); core
0002's `app.trip_visible` didn't, so a family-visible candidate made its purpose's name readable
(delta review M-9, D-410)."""

from django.db import migrations

FORWARD = r"""
CREATE OR REPLACE FUNCTION app.can_view_purpose(pu bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT app.is_family() AND EXISTS (
    SELECT 1 FROM trips_purpose p WHERE p.id = pu AND (
      p.owner_id = app.user_id()
      OR EXISTS (SELECT 1 FROM trips_trip tr
                  WHERE tr.purpose_id = p.id AND app.can_view_trip(tr.id))))
$$;
"""

REVERSE = r"""
CREATE OR REPLACE FUNCTION app.can_view_purpose(pu bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT app.is_family() AND EXISTS (
    SELECT 1 FROM trips_purpose p WHERE p.id = pu AND (
      p.owner_id = app.user_id()
      OR EXISTS (SELECT 1 FROM trips_trip tr
                  WHERE tr.purpose_id = p.id
                    AND app.trip_visible(tr.owner_id, tr.visibility, tr.id))))
$$;
"""


class Migration(migrations.Migration):
    dependencies = [("core", "0004_no_transfer_context")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
