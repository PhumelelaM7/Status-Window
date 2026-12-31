"""Open every feature for accounts that already exist.

New hunters after this migration start at step 0. Anyone already
in the database, including MostOddUser, keeps the full System.
"""

from django.db import migrations


def grandfather_existing_users(apps, schema_editor):
    """Mark every current user as fully unlocked and already announced."""

    User = apps.get_model("auth", "User")
    UnlockState = apps.get_model("sensei", "UnlockState")
    for user in User.objects.all().iterator():
        UnlockState.objects.update_or_create(
            user=user,
            defaults={
                "step": 4,
                "announced_step": 4,
                "grandfathered": True,
            },
        )


def noop_reverse(apps, schema_editor):
    """Grandfathering is not undone; unlocks stay permanent."""

    return None


class Migration(migrations.Migration):

    dependencies = [
        ("sensei", "0002_unlock_state"),
    ]

    operations = [
        migrations.RunPython(grandfather_existing_users, noop_reverse),
    ]
