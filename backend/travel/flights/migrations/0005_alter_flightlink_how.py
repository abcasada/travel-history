"""Flight records matched to legs that trip detection made (item 18, D-200), and trip
detection's write guard on flight links (trips 0010): under the `detection` context no link of
a confirmed, locked or edited trip's leg moves."""

from django.db import migrations, models

FORWARD = """
CREATE TRIGGER flightlink_detection_guard BEFORE INSERT OR UPDATE OR DELETE ON flights_flightlink
FOR EACH ROW EXECUTE FUNCTION app.guard_detection_part('leg_id', 'leg');
"""

BACKWARD = "DROP TRIGGER flightlink_detection_guard ON flights_flightlink;"


class Migration(migrations.Migration):

    dependencies = [
        ('flights', '0004_flightlink_rls'),
        ('trips', '0010_tripdetection'),
    ]

    operations = [
        migrations.AlterField(
            model_name='flightlink',
            name='how',
            field=models.CharField(choices=[('created', 'Leg made from the record'), ('matched', 'Matched an existing leg'), ('detected', 'Matched a leg detected from location history')], max_length=8),
        ),
        migrations.RunSQL(FORWARD, BACKWARD),
    ]
