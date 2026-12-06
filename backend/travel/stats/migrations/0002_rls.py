from django.db import migrations

# Territory statistics (item 28, D-180): derived rows per trip. Whoever may see the trip sees
# its rows (so a person's statistics show each viewer exactly the trips they could open); only
# the trip's owner writes them, because the refresh always runs as the owner
# (travel.stats.territories.refresh_owner). Nothing here is public: the public renderer reads
# only its snapshot tables (permissions.md §6.5).
SQL = """
ALTER TABLE stats_territoryvisit ENABLE ROW LEVEL SECURITY;
CREATE POLICY territoryvisit_select ON stats_territoryvisit FOR SELECT TO travel_app
  USING ((SELECT app.is_family()) AND app.can_view_trip(trip_id));
CREATE POLICY territoryvisit_write ON stats_territoryvisit FOR ALL TO travel_app
  USING (app.trip_owner(trip_id) = app.user_id() AND (SELECT app.can_create()))
  WITH CHECK (app.trip_owner(trip_id) = app.user_id() AND (SELECT app.can_create()));

ALTER TABLE stats_tripterritorystate ENABLE ROW LEVEL SECURITY;
CREATE POLICY tripterritorystate_select ON stats_tripterritorystate FOR SELECT TO travel_app
  USING ((SELECT app.is_family()) AND app.can_view_trip(trip_id));
CREATE POLICY tripterritorystate_write ON stats_tripterritorystate FOR ALL TO travel_app
  USING (app.trip_owner(trip_id) = app.user_id() AND (SELECT app.can_create()))
  WITH CHECK (app.trip_owner(trip_id) = app.user_id() AND (SELECT app.can_create()));
"""

REVERSE = """
DROP POLICY IF EXISTS territoryvisit_select ON stats_territoryvisit;
DROP POLICY IF EXISTS territoryvisit_write ON stats_territoryvisit;
ALTER TABLE stats_territoryvisit DISABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tripterritorystate_select ON stats_tripterritorystate;
DROP POLICY IF EXISTS tripterritorystate_write ON stats_tripterritorystate;
ALTER TABLE stats_tripterritorystate DISABLE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("stats", "0001_initial"), ("core", "0003_job_user_enumerator")]
    operations = [migrations.RunSQL(SQL, REVERSE)]
