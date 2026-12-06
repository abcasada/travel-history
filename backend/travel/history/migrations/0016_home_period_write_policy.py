"""Home periods are written only by Members and the Admin (work-order item 15, D-160).

The write policy from core 0002 let any family account, Viewers included, write the periods it
manages; the permission matrix (permissions.md §6.3) gives Viewers only family-shared periods,
read-only, as for the rest of the history they don't have. Reading is unchanged."""

from django.db import migrations

FORWARD = """
DROP POLICY home_write ON history_homeperiod;
CREATE POLICY home_write ON history_homeperiod FOR ALL TO travel_app
  USING (managed_by_id = app.user_id() AND app.can_create())
  WITH CHECK (managed_by_id = app.user_id() AND app.can_create()
              AND app.manages_person(person_id));
"""

BACKWARD = """
DROP POLICY home_write ON history_homeperiod;
CREATE POLICY home_write ON history_homeperiod FOR ALL TO travel_app
  USING (managed_by_id = app.user_id() AND app.is_family())
  WITH CHECK (managed_by_id = app.user_id() AND app.is_family()
              AND app.manages_person(person_id));
"""


class Migration(migrations.Migration):
    dependencies = [("history", "0015_coverage_report")]

    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
