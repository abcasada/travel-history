from django.db import migrations

# Raw history of their owner, like the records (flights 0002): only the owner reads or changes
# a link, never the Admin. A link may point only at a leg its owner may edit, so no one can tie
# their flights to someone else's leg (milestone 3.3, D-123).
SQL = """
ALTER TABLE flights_flightlink ENABLE ROW LEVEL SECURITY;
CREATE POLICY own_all ON flights_flightlink FOR ALL TO travel_app
  USING (owner_id = app.user_id() AND (SELECT app.is_family()))
  WITH CHECK (owner_id = app.user_id() AND (SELECT app.can_create())
              AND (leg_id IS NULL OR app.can_edit_leg(leg_id)));
"""

REVERSE = """
DROP POLICY IF EXISTS own_all ON flights_flightlink;
ALTER TABLE flights_flightlink DISABLE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("flights", "0003_flightlink")]
    operations = [migrations.RunSQL(SQL, REVERSE)]
