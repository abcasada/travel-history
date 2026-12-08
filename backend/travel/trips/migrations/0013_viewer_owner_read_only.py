"""Viewers are read-only on trips they own too (work-order item 33, D-300; PLAN.md §6.3, D-27).

A Viewer can own a trip only by having made it as a Member before becoming a Viewer. The
matrix says Viewers change nothing, but the core-edit rule only asked "the owner, or the Admin",
so such a Viewer could still edit, delete or re-cover the trip, and delete what a removed
participant left on it (Q-16). Now each of those needs `app.can_create()` (Admin or Member),
like every contribution already does. Nothing is lost: the trip stays as it is until its owner
is a Member again (or it is transferred, item 35), and the Admin still edits it as before.
`travel.core.policy` (`can_edit_trip_core`, `can_delete_trip`, `can_delete_left_contribution`)
agrees.
"""

from django.db import migrations

FORWARD = r"""
CREATE OR REPLACE FUNCTION app.can_edit_trip_core(t bigint) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT app.can_create() AND (
    app.trip_owner(t) = app.user_id() OR (app.is_admin() AND app.can_view_trip(t)))
$$;

CREATE OR REPLACE FUNCTION app.can_delete_left_contribution(t bigint, author bigint)
RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT app.can_create() AND app.trip_owner(t) = app.user_id()
     AND author IS DISTINCT FROM app.user_id()
     AND NOT coalesce(app.is_person_on_trip(t, app.user_person(author)), false)
$$;

DROP POLICY trip_update ON trips_trip;
CREATE POLICY trip_update ON trips_trip FOR UPDATE TO travel_app
  USING (app.can_create() AND (owner_id = app.user_id()
         OR (app.is_admin() AND status = 'confirmed'
             AND app.trip_visible(owner_id, visibility, id))))
  WITH CHECK (app.can_create() AND (owner_id = app.user_id()
              OR (app.is_admin() AND status = 'confirmed')));

DROP POLICY trip_delete ON trips_trip;
CREATE POLICY trip_delete ON trips_trip FOR DELETE TO travel_app
  USING (owner_id = app.user_id() AND app.can_create());
"""

BACKWARD = r"""
CREATE OR REPLACE FUNCTION app.can_edit_trip_core(t bigint) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT app.is_family() AND (
    app.trip_owner(t) = app.user_id() OR (app.is_admin() AND app.can_view_trip(t)))
$$;

CREATE OR REPLACE FUNCTION app.can_delete_left_contribution(t bigint, author bigint)
RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT app.is_family() AND app.trip_owner(t) = app.user_id()
     AND author IS DISTINCT FROM app.user_id()
     AND NOT coalesce(app.is_person_on_trip(t, app.user_person(author)), false)
$$;

DROP POLICY trip_update ON trips_trip;
CREATE POLICY trip_update ON trips_trip FOR UPDATE TO travel_app
  USING (app.is_family() AND (owner_id = app.user_id()
         OR (app.is_admin() AND status = 'confirmed'
             AND app.trip_visible(owner_id, visibility, id))))
  WITH CHECK (app.is_family() AND (owner_id = app.user_id()
              OR (app.is_admin() AND status = 'confirmed')));

DROP POLICY trip_delete ON trips_trip;
CREATE POLICY trip_delete ON trips_trip FOR DELETE TO travel_app
  USING (owner_id = app.user_id() AND app.is_family());
"""


class Migration(migrations.Migration):
    dependencies = [("trips", "0012_map_match")]

    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
