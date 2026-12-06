"""Daily coverage rows for the bake-off (work-order item 12, T10; tracking.md §9.3, D-140).

`history_coveragereport` existed since 0001 (with its RLS policy, core 0002 / history 0007) but
nothing wrote it. Its rows are derived and rebuilt by travel/history/coverage.py, so existing
rows (there should be none) are simply dropped rather than given made-up zones. The policy is
unchanged: own rows only, Admin and Member (`app.is_family()`)."""

import datetime as dt

from django.contrib.postgres.fields import ArrayField
from django.db import migrations, models

SOURCES = [
    ("owntracks", "OwnTracks"),
    ("overland", "Overland"),
    ("gpslogger", "GPSLogger"),
    ("colota", "Colota"),
    ("google_raw", "Google raw signal"),
    ("google_path", "Google timeline path"),
    ("gpx", "GPX"),
    ("other", "Other"),
    ("google", "Google Timeline (all)"),
    ("tracking", "Self-hosted tracking (all)"),
]


class Migration(migrations.Migration):
    dependencies = [("history", "0014_trip_sheet")]

    operations = [
        migrations.RunSQL("DELETE FROM history_coveragereport;", migrations.RunSQL.noop),
        migrations.RenameField("coveragereport", "gap_hours", "empty_hours"),
        migrations.AlterField(
            "coveragereport",
            "empty_hours",
            ArrayField(models.PositiveSmallIntegerField(), blank=True, default=list, size=None),
        ),
        migrations.AlterField(
            "coveragereport", "source", models.CharField(choices=SOURCES, max_length=16)
        ),
        migrations.AddField(
            "coveragereport", "tz", models.CharField(default="UTC", max_length=64)
        ),
        migrations.AddField(
            "coveragereport",
            "tz_source",
            models.CharField(
                choices=[
                    ("home", "Home period"),
                    ("points", "The day's points"),
                    ("account", "Account preference"),
                    ("utc", "UTC (nothing else known)"),
                ],
                default="utc",
                max_length=8,
            ),
        ),
        migrations.AddField(
            "coveragereport",
            "day_start",
            models.DateTimeField(default=dt.datetime(1970, 1, 1, tzinfo=dt.UTC)),
            preserve_default=False,
        ),
        migrations.AddField(
            "coveragereport", "hours_in_day", models.PositiveSmallIntegerField(default=24)
        ),
        migrations.AddField(
            "coveragereport", "hours_covered", models.PositiveSmallIntegerField(default=0)
        ),
        migrations.AddField(
            "coveragereport", "longest_gap_s", models.PositiveIntegerField(default=0)
        ),
    ]
