"""Map matching of drive legs (work-order item 24, routing.md §13.3, D-270).

`trips_mapmatch` records each attempt. Its rows belong to the leg's points owner (the trip
owner for a core leg, the author for a contributed one): the match reads their raw history,
so attempts are theirs alone, like the history. They may create one only for a leg they may
also give a new route version (`app.can_edit_leg`, as `route_insert` checks).
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


FORWARD = """
CREATE FUNCTION app.leg_points_owner(l bigint) RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT CASE WHEN lg.is_contribution THEN lg.author_id ELSE tr.owner_id END
    FROM trips_leg lg JOIN trips_trip tr ON tr.id = lg.trip_id WHERE lg.id = l
$$;

ALTER TABLE trips_mapmatch ENABLE ROW LEVEL SECURITY;
CREATE POLICY own_all ON trips_mapmatch FOR ALL TO travel_app
  USING (owner_id = app.user_id() AND app.is_family())
  WITH CHECK (owner_id = app.user_id() AND app.can_create() AND app.can_edit_leg(leg_id)
              AND app.leg_points_owner(leg_id) = owner_id);
"""

BACKWARD = """
DROP POLICY own_all ON trips_mapmatch;
DROP FUNCTION app.leg_points_owner(bigint);
"""


class Migration(migrations.Migration):

    dependencies = [
        ('trips', '0011_place_made_by_detection'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='MapMatch',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('status', models.CharField(choices=[('queued', 'Queued'), ('matched', 'Matched'), ('failed', 'Failed')], default='queued', max_length=16)),
                ('reason', models.CharField(blank=True, choices=[('', '—'), ('no_points', "Too few location points in the leg's time"), ('outside_coverage', 'Outside the road data'), ('no_match', 'No road matched'), ('unavailable', 'Road matching unavailable'), ('superseded', 'The route changed meanwhile'), ('not_eligible', 'The leg can no longer be matched')], default='', max_length=32)),
                ('trigger', models.CharField(choices=[('confirm', 'Trip confirmed'), ('manual', 'Match to roads'), ('backfill', 'Nightly backfill')], max_length=16)),
                ('coverage', models.CharField(blank=True, max_length=64)),
                ('stats', models.JSONField(blank=True, default=dict)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('finished_at', models.DateTimeField(blank=True, null=True)),
                ('leg', models.ForeignKey(on_delete=django.db.models.deletion.DB_CASCADE, related_name='+', to='trips.leg')),
                ('owner', models.ForeignKey(on_delete=django.db.models.deletion.DB_CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('route', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DB_SET_NULL, related_name='+', to='trips.route')),
                ('source_route', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DB_SET_NULL, related_name='+', to='trips.route')),
            ],
            options={
                'indexes': [models.Index(fields=['leg', '-created_at'], name='mapmatch_leg_idx')],
                'constraints': [models.UniqueConstraint(condition=models.Q(('status', 'queued')), fields=('leg',), name='mapmatch_one_queued')],
            },
        ),
        migrations.RunSQL(FORWARD, BACKWARD),
    ]
