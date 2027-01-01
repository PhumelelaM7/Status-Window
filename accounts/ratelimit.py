"""DB-backed request counters for login and public forms.

LocMem cache is per-process and resets on reload, so these limits
live in RateLimitHit rows. Windows are counted from now backwards.
"""

from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .models import RateLimitHit


RATE_LIMIT_MESSAGE = (
    "The System is cooling down. Wait a while, then try that form again."
)


def _setting_int(name, default):
    """Read a positive integer setting, falling back to default."""

    raw = getattr(settings, name, default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = default
    return max(0, value)


def login_ip_limit():
    """Failed or attempted logins allowed per IP in the login window."""

    return _setting_int("RATE_LIMIT_LOGIN_IP", 10)


def login_username_limit():
    """Login attempts allowed per username in the login window."""

    return _setting_int("RATE_LIMIT_LOGIN_USERNAME", 10)


def login_window_seconds():
    """Login window length. Default 15 minutes."""

    return _setting_int("RATE_LIMIT_LOGIN_WINDOW_SECONDS", 15 * 60)


def signup_ip_limit():
    """Signups allowed per IP per hour."""

    return _setting_int("RATE_LIMIT_SIGNUP_IP", 5)


def reset_ip_limit():
    """Password-reset posts allowed per IP per hour."""

    return _setting_int("RATE_LIMIT_RESET_IP", 5)


def support_ip_limit():
    """Support-form posts allowed per IP per day."""

    return _setting_int("RATE_LIMIT_SUPPORT_IP", 10)


def waitlist_ip_limit():
    """Waitlist posts allowed per IP per day."""

    return _setting_int("RATE_LIMIT_WAITLIST_IP", 10)


def hit_count(bucket, ident, window_seconds):
    """How many hits this bucket+ident has inside the window."""

    if not ident:
        ident = "unknown"
    since = timezone.now() - timedelta(seconds=max(1, int(window_seconds)))
    return RateLimitHit.objects.filter(
        bucket=bucket,
        ident=ident[:255],
        created_at__gte=since,
    ).count()


def record_hit(bucket, ident):
    """Store one attempt. Call this for every counted POST."""

    RateLimitHit.objects.create(
        bucket=bucket,
        ident=(ident or "unknown")[:255],
    )


def too_many(bucket, ident, limit, window_seconds):
    """True when the next attempt would exceed the limit."""

    if limit <= 0:
        return True
    return hit_count(bucket, ident, window_seconds) >= limit


def prune_old_hits(days=2):
    """Drop counters older than a couple of days."""

    cutoff = timezone.now() - timedelta(days=days)
    deleted, _ = RateLimitHit.objects.filter(created_at__lt=cutoff).delete()
    return deleted
