"""Trip detection (work-order item 18, trip-detection.md §11.10, D-200).

1. `trips_tripdetection`: the evidence of a detected trip, own-only like the raw history it
   comes from (it stays its owner's after the trip is confirmed and shared).
2. Candidates are their owner's alone until confirmed, whatever their visibility: a guess made
   from someone's raw history isn't shared before they accept it (not even with the Admin).
3. The `detection` system context: trip detection writes under it, and these triggers refuse
   any change it would make to a trip that is confirmed, locked or edited in the app, or to
   such a trip's legs, stops, participants, routes and flight links (rule 7). Flagging one for
   review (`needs_review`, a review flag) is the only write allowed there.
"""

import django.contrib.postgres.fields.ranges
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

FORWARD = """
ALTER TABLE trips_tripdetection ENABLE ROW LEVEL SECURITY;
CREATE POLICY own_all ON trips_tripdetection FOR ALL TO travel_app
  USING (owner_id = app.user_id() AND app.is_family())
  WITH CHECK (owner_id = app.user_id() AND app.can_create()
              AND app.trip_owner(trip_id) = owner_id);

-- Candidates: their owner's alone until confirmed (policy.can_view_trip agrees).
CREATE OR REPLACE FUNCTION app.can_view_trip(t bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT EXISTS (SELECT 1 FROM trips_trip tr
                  WHERE tr.id = t AND app.trip_visible(tr.owner_id, tr.visibility, tr.id)
                    AND (tr.status = 'confirmed' OR tr.owner_id = app.user_id()))
$$;
DROP POLICY trip_select ON trips_trip;
CREATE POLICY trip_select ON trips_trip FOR SELECT TO travel_app
  USING (app.trip_visible(owner_id, visibility, id)
         AND (status = 'confirmed' OR owner_id = app.user_id()));
DROP POLICY trip_update ON trips_trip;
CREATE POLICY trip_update ON trips_trip FOR UPDATE TO travel_app
  USING (app.is_family() AND (owner_id = app.user_id()
         OR (app.is_admin() AND status = 'confirmed'
             AND app.trip_visible(owner_id, visibility, id))))
  WITH CHECK (app.is_family() AND (owner_id = app.user_id()
              OR (app.is_admin() AND status = 'confirmed')));

-- Trip detection's write guard (rule 7).
CREATE FUNCTION app.trip_protected(t bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT EXISTS (SELECT 1 FROM trips_trip
                  WHERE id = t
                    AND (status <> 'candidate' OR locked OR edited_in_app_at IS NOT NULL))
$$;

CREATE FUNCTION app.guard_detection_trip() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF app.ctx() <> 'detection' THEN
    RETURN COALESCE(NEW, OLD);
  END IF;
  IF TG_OP <> 'INSERT'
     AND (OLD.status <> 'candidate' OR OLD.locked OR OLD.edited_in_app_at IS NOT NULL) THEN
    IF TG_OP = 'DELETE'
       OR (to_jsonb(NEW) - 'needs_review' - 'updated_at')
          IS DISTINCT FROM (to_jsonb(OLD) - 'needs_review' - 'updated_at') THEN
      RAISE EXCEPTION 'trip detection never changes a confirmed, locked or edited trip'
        USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
  END IF;
  IF TG_OP <> 'DELETE'
     AND (NEW.status <> 'candidate' OR NEW.locked OR NEW.edited_in_app_at IS NOT NULL) THEN
    RAISE EXCEPTION 'trip detection makes only unreviewed candidates'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN COALESCE(NEW, OLD);
END $$;
CREATE TRIGGER trip_detection_guard BEFORE INSERT OR UPDATE OR DELETE ON trips_trip
FOR EACH ROW EXECUTE FUNCTION app.guard_detection_trip();

-- A row of a trip's parts: its trip directly (TG_ARGV[1] = 'trip') or through its leg ('leg').
CREATE FUNCTION app.detection_row_trip(r jsonb, col text, via text) RETURNS bigint
LANGUAGE sql STABLE AS $$
  SELECT CASE WHEN via = 'leg' THEN app.leg_trip((r ->> col)::bigint)
              ELSE (r ->> col)::bigint END
$$;

CREATE FUNCTION app.guard_detection_part() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF app.ctx() <> 'detection' THEN
    RETURN COALESCE(NEW, OLD);
  END IF;
  IF (TG_OP <> 'INSERT' AND app.trip_protected(
        app.detection_row_trip(to_jsonb(OLD), TG_ARGV[0], TG_ARGV[1])))
     OR (TG_OP <> 'DELETE' AND app.trip_protected(
        app.detection_row_trip(to_jsonb(NEW), TG_ARGV[0], TG_ARGV[1]))) THEN
    RAISE EXCEPTION 'trip detection never changes a confirmed, locked or edited trip'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN COALESCE(NEW, OLD);
END $$;
CREATE TRIGGER leg_detection_guard BEFORE INSERT OR UPDATE OR DELETE ON trips_leg
FOR EACH ROW EXECUTE FUNCTION app.guard_detection_part('trip_id', 'trip');
CREATE TRIGGER stop_detection_guard BEFORE INSERT OR UPDATE OR DELETE ON trips_stop
FOR EACH ROW EXECUTE FUNCTION app.guard_detection_part('trip_id', 'trip');
CREATE TRIGGER participant_detection_guard
BEFORE INSERT OR UPDATE OR DELETE ON trips_tripparticipant
FOR EACH ROW EXECUTE FUNCTION app.guard_detection_part('trip_id', 'trip');
CREATE TRIGGER legoverride_detection_guard
BEFORE INSERT OR UPDATE OR DELETE ON trips_legparticipantoverride
FOR EACH ROW EXECUTE FUNCTION app.guard_detection_part('leg_id', 'leg');
CREATE TRIGGER route_detection_guard BEFORE INSERT OR DELETE ON trips_route
FOR EACH ROW EXECUTE FUNCTION app.guard_detection_part('leg_id', 'leg');
"""

BACKWARD = """
DROP TRIGGER route_detection_guard ON trips_route;
DROP TRIGGER legoverride_detection_guard ON trips_legparticipantoverride;
DROP TRIGGER participant_detection_guard ON trips_tripparticipant;
DROP TRIGGER stop_detection_guard ON trips_stop;
DROP TRIGGER leg_detection_guard ON trips_leg;
DROP TRIGGER trip_detection_guard ON trips_trip;
DROP FUNCTION app.guard_detection_part();
DROP FUNCTION app.detection_row_trip(jsonb, text, text);
DROP FUNCTION app.guard_detection_trip();
DROP FUNCTION app.trip_protected(bigint);
DROP POLICY trip_update ON trips_trip;
CREATE POLICY trip_update ON trips_trip FOR UPDATE TO travel_app
  USING (app.is_family() AND (owner_id = app.user_id()
         OR (app.is_admin() AND app.trip_visible(owner_id, visibility, id))))
  WITH CHECK (app.is_family() AND (owner_id = app.user_id() OR app.is_admin()));
DROP POLICY trip_select ON trips_trip;
CREATE POLICY trip_select ON trips_trip FOR SELECT TO travel_app
  USING (app.trip_visible(owner_id, visibility, id));
CREATE OR REPLACE FUNCTION app.can_view_trip(t bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT EXISTS (SELECT 1 FROM trips_trip tr
                  WHERE tr.id = t AND app.trip_visible(tr.owner_id, tr.visibility, tr.id))
$$;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('history', '0016_home_period_write_policy'),
        ('trips', '0009_place_geocode'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='TripDetection',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('overnight', 'Overnight trip'), ('day', 'Day trip')], max_length=16)),
                ('fingerprint', models.CharField(max_length=64)),
                ('time_range', django.contrib.postgres.fields.ranges.DateTimeRangeField()),
                ('content_hash', models.CharField(max_length=64)),
                ('source_hash', models.CharField(max_length=64)),
                ('flagged_source_hash', models.CharField(blank=True, max_length=64)),
                ('algorithm', models.CharField(max_length=32)),
                ('evidence', models.JSONField(blank=True, default=dict)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('owner', models.ForeignKey(on_delete=django.db.models.deletion.DB_CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('run', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DB_SET_NULL, related_name='+', to='history.detectionrun')),
                ('trip', models.OneToOneField(on_delete=django.db.models.deletion.DB_CASCADE, related_name='detection', to='trips.trip')),
            ],
            options={
                'indexes': [models.Index(fields=['owner', 'fingerprint'], name='tripdetection_owner_fp_idx')],
            },
        ),
        migrations.RunSQL(FORWARD, BACKWARD),
    ]
