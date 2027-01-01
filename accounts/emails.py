"""Case-insensitive email helpers for signup, profile, and login."""

from collections import defaultdict

from django.contrib.auth.models import User


def normalize_email(value):
    """Return a stripped email, or empty string."""

    return (value or "").strip()


def email_key(value):
    """Return the case-insensitive lookup key for an email."""

    return normalize_email(value).lower()


def users_with_email(email, exclude_pk=None):
    """Users whose email matches `email`, ignoring case."""

    key = email_key(email)
    if not key:
        return User.objects.none()
    queryset = User.objects.filter(email__iexact=key)
    if exclude_pk is not None:
        queryset = queryset.exclude(pk=exclude_pk)
    return queryset


def email_is_taken(email, exclude_pk=None):
    """True when another account already uses this email, ignoring case."""

    return users_with_email(email, exclude_pk=exclude_pk).exists()


def duplicate_email_groups(user_model=None):
    """Map lowercased emails to the user rows that share them.

    Empty emails are ignored. Used by the data migration so a unique
    constraint is added only when it would not fail.
    """

    model = user_model or User
    groups = defaultdict(list)
    for user in model.objects.exclude(email="").exclude(email__isnull=True):
        key = email_key(user.email)
        if not key:
            continue
        groups[key].append(user)
    return {key: rows for key, rows in groups.items() if len(rows) > 1}


def format_duplicate_report(groups):
    """Human-readable duplicate email report. Does not delete rows."""

    if not groups:
        return "No duplicate emails found."
    lines = [
        "Duplicate emails found. No rows were deleted.",
        "A database unique constraint on Lower(email) was not added.",
        "Form validation still blocks new duplicates.",
    ]
    for key in sorted(groups):
        rows = groups[key]
        labels = ", ".join(
            f"{getattr(user, 'username', '?')} (id={getattr(user, 'pk', '?')})"
            for user in rows
        )
        lines.append(f"{key}: {labels}")
    return "\n".join(lines)
