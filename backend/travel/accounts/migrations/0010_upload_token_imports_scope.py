"""The `imports` upload-token scope (work-order item 44c, D-430): Timeline and GPX uploads from
the companion. Opt-in at pairing, never given to an existing token (a widening is a new pairing,
D-390). History migration 0017 opens the import uploads to it."""

import django.contrib.postgres.fields
from django.db import migrations, models

import travel.accounts.models

SCOPES = [
    ("photos", "Photo uploads"),
    ("trips_read", "Trip list for the picker"),
    ("imports", "Location history uploads"),
]


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0009_upload_token_scopes"),
    ]

    operations = [
        migrations.AlterField(
            model_name="uploadtoken",
            name="scopes",
            field=django.contrib.postgres.fields.ArrayField(
                base_field=models.CharField(choices=SCOPES, max_length=16),
                default=travel.accounts.models.default_upload_scopes,
                size=None,
            ),
        ),
        migrations.RemoveConstraint(
            model_name="uploadtoken",
            name="uploadtoken_scopes_known",
        ),
        migrations.AddConstraint(
            model_name="uploadtoken",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("scopes__contains", ["photos"]),
                    ("scopes__contained_by", ["photos", "trips_read", "imports"]),
                ),
                name="uploadtoken_scopes_known",
            ),
        ),
    ]
