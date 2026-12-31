# Audience with Thoth after a hunter completes a goal.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("goals", "0005_goal_user"),
        ("sensei", "0005_mind_training_completion"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ThothAudience",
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
                ("goal_title", models.CharField(max_length=200)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("verdict", models.TextField()),
                ("title_granted", models.CharField(max_length=80)),
                ("xp_awarded", models.IntegerField(default=0)),
                ("rank_before", models.CharField(max_length=1)),
                ("rank_after", models.CharField(max_length=1)),
                ("penalty_lifted", models.BooleanField(default=False)),
                ("seen", models.BooleanField(default=False)),
                (
                    "persona_version",
                    models.CharField(default="thoth-v1", max_length=32),
                ),
                ("quests_kept", models.PositiveIntegerField(default=0)),
                ("quests_missed", models.PositiveIntegerField(default=0)),
                ("days_taken", models.PositiveIntegerField(default=0)),
                (
                    "goal",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="thoth_audiences",
                        to="goals.goal",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="thoth_audiences",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at", "-id"],
            },
        ),
        migrations.AddConstraint(
            model_name="thothaudience",
            constraint=models.UniqueConstraint(
                condition=models.Q(("goal__isnull", False)),
                fields=("goal",),
                name="unique_thoth_audience_per_goal",
            ),
        ),
    ]
