"""An optional nickname on a person (work-order item 47, D-500). Row-level security is
unchanged: the column follows the row's policies (`person_update`: the managing user or the
Admin). The public builder copies only `display_name` (§6.5), and the person trigger rebuilds
pages only when that changes, so a nickname never reaches a snapshot."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0011_public_profile_indexing"),
    ]

    operations = [
        migrations.AddField(
            model_name="person",
            name="nickname",
            field=models.CharField(blank=True, db_default="", default="", max_length=80),
        ),
    ]
