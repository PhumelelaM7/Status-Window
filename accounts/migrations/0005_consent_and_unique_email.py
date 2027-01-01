# Consent fields plus a case-insensitive unique email check.

from django.db import migrations, models
from django.db.models import Q
from django.db.models.functions import Lower


CONSTRAINT_NAME = "unique_auth_user_email_ci"


def _duplicate_groups(User):
    """Group users that share an email, ignoring case. Skip blanks."""

    groups = {}
    for user in User.objects.exclude(email="").exclude(email__isnull=True):
        key = (user.email or "").strip().lower()
        if not key:
            continue
        groups.setdefault(key, []).append(user)
    return {key: rows for key, rows in groups.items() if len(rows) > 1}


def add_unique_email_if_safe(apps, schema_editor):
    """Add Lower(email) uniqueness only when no duplicates exist.

    Duplicates are reported and left in place. Form validation still
    blocks new collisions when the constraint cannot be added.
    """

    User = apps.get_model("auth", "User")
    groups = _duplicate_groups(User)
    if groups:
        print("Duplicate emails found. No rows were deleted.")
        print("A database unique constraint on Lower(email) was not added.")
        print("Form validation still blocks new duplicates.")
        for key in sorted(groups):
            labels = ", ".join(
                f"{user.username} (id={user.pk})" for user in groups[key]
            )
            print(f"{key}: {labels}")
        return

    constraint = models.UniqueConstraint(
        Lower("email"),
        condition=~Q(email=""),
        name=CONSTRAINT_NAME,
    )
    schema_editor.add_constraint(User, constraint)


def drop_unique_email_if_present(apps, schema_editor):
    """Remove the Lower(email) constraint when reversing this migration."""

    User = apps.get_model("auth", "User")
    constraint = models.UniqueConstraint(
        Lower("email"),
        condition=~Q(email=""),
        name=CONSTRAINT_NAME,
    )
    try:
        schema_editor.remove_constraint(User, constraint)
    except Exception:
        # The forward step skipped the constraint because of duplicates.
        pass


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0004_ratelimithit"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        migrations.AddField(
            model_name="profile",
            name="terms_consent_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="profile",
            name="terms_consent_version",
            field=models.CharField(blank=True, max_length=32),
        ),
        migrations.RunPython(
            add_unique_email_if_safe,
            drop_unique_email_if_present,
        ),
    ]
