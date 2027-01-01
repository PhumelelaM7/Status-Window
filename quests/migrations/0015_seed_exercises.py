from django.db import migrations


def seed_library(apps, schema_editor):
    """Insert the 12 starter exercises. Does not touch user quests."""

    Exercise = apps.get_model("quests", "Exercise")
    from quests.workouts import EXERCISE_SEED

    for row in EXERCISE_SEED:
        Exercise.objects.update_or_create(
            slug=row["slug"],
            defaults={key: value for key, value in row.items() if key != "slug"},
        )


def unseed_library(apps, schema_editor):
    """Remove only the seeded library rows."""

    Exercise = apps.get_model("quests", "Exercise")
    from quests.workouts import EXERCISE_SEED

    Exercise.objects.filter(
        slug__in=[row["slug"] for row in EXERCISE_SEED]
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("quests", "0014_workout_exercises"),
    ]

    operations = [
        migrations.RunPython(seed_library, unseed_library),
    ]
