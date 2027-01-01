# Generated manually for the morning Essential pick.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("sensei", "0009_weeklyreckoning"),
    ]

    operations = [
        migrations.AddField(
            model_name="morningbriefing",
            name="essential_pick_recorded",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="morningbriefing",
            name="essential_pick_skipped",
            field=models.BooleanField(default=False),
        ),
    ]
