# Generated for Mind Training daily completions.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("sensei", "0004_anonymous_counsel_turn"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="MindTrainingCompletion",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("drill_key", models.CharField(max_length=40)),
                ("date", models.DateField()),
                ("score", models.PositiveSmallIntegerField()),
                ("score_max", models.PositiveSmallIntegerField()),
                ("points_awarded", models.IntegerField(default=0)),
                ("xp_awarded", models.IntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="mind_training_completions",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["-date", "-id"],
            },
        ),
        migrations.AddConstraint(
            model_name="mindtrainingcompletion",
            constraint=models.UniqueConstraint(
                fields=("user", "date"),
                name="unique_mind_training_per_day",
            ),
        ),
    ]
