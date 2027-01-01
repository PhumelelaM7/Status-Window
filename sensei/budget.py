"""One Groq budget for every Mitoshi call.

Per-user daily caps, a global tokens-per-minute ceiling, and a
pause after HTTP 429 all live in the database so a process reload
cannot reset them. Estimates use chars/4 of the prompt plus
max_tokens. Callers that cannot spend the budget use the
deterministic in-character fallback.
"""

from datetime import datetime, time, timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import GroqCallLog, GroqMinuteBudget, GroqPauseState


DEFAULT_DAILY_GROQ_LIMIT = 25
DEFAULT_TOKENS_PER_MINUTE = 7000
DEFAULT_PAUSE_SECONDS = 30


class GroqSkipped(RuntimeError):
    """Raised when Groq must not be called; callers fall back."""


def _setting_int(name, default):
    """Read an integer setting with a safe fallback."""

    raw = getattr(settings, name, default)
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def daily_groq_limit():
    """Per-user Groq calls allowed since local midnight."""

    return max(0, _setting_int("SENSEI_DAILY_GROQ_LIMIT", DEFAULT_DAILY_GROQ_LIMIT))


def tokens_per_minute_limit():
    """Global estimated-token ceiling for the current clock minute."""

    return max(0, _setting_int("SENSEI_GROQ_TOKENS_PER_MINUTE", DEFAULT_TOKENS_PER_MINUTE))


def default_pause_seconds():
    """Pause length when Groq 429 has no Retry-After header."""

    return max(1, _setting_int("SENSEI_GROQ_PAUSE_SECONDS", DEFAULT_PAUSE_SECONDS))


def estimate_tokens(messages, max_tokens=None):
    """chars/4 of every prompt plus the reserved completion tokens."""

    chars = 0
    for row in messages or []:
        chars += len(str((row or {}).get("content") or ""))
    reserved = 0
    if max_tokens:
        try:
            reserved = max(0, int(max_tokens))
        except (TypeError, ValueError):
            reserved = 0
    return (chars // 4) + reserved


def groq_calls_today(user):
    """How many Groq calls this user has already spent today."""

    if user is None or not getattr(user, "pk", None):
        return 0
    start = timezone.make_aware(datetime.combine(timezone.localdate(), time.min))
    return GroqCallLog.objects.filter(user=user, created_at__gte=start).count()


def groq_calls_remaining(user):
    """Leftover per-user Groq calls for today."""

    return max(0, daily_groq_limit() - groq_calls_today(user))


def _minute_stamp(now=None):
    """UTC minute bucket used as the token-budget key."""

    now = now or timezone.now()
    return now.replace(second=0, microsecond=0)


def groq_is_paused(now=None):
    """True while a 429 pause is still in force."""

    now = now or timezone.now()
    row = GroqPauseState.objects.filter(pk=1).first()
    return bool(row and row.paused_until and row.paused_until > now)


def pause_groq(seconds=None):
    """Stop every Groq call until paused_until."""

    wait = default_pause_seconds() if seconds is None else max(1, int(seconds))
    until = timezone.now() + timedelta(seconds=wait)
    GroqPauseState.objects.update_or_create(
        pk=1,
        defaults={"paused_until": until},
    )
    return until


def retry_after_seconds(exc):
    """Read Retry-After from a Groq 429, else the default pause."""

    headers = getattr(exc, "headers", None) or getattr(exc, "hdrs", None)
    raw = None
    if headers is not None:
        raw = headers.get("Retry-After") or headers.get("retry-after")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = default_pause_seconds()
    return max(1, value)


def reserve_groq_call(user, messages, max_tokens=None, kind="chat"):
    """Record a Groq call or raise GroqSkipped when a cap is hit.

    The reservation happens before the network so a timeout still
    counts against the budget and cannot stampede the free tier.
    """

    if groq_is_paused():
        raise GroqSkipped("groq-paused")

    estimate = estimate_tokens(messages, max_tokens)
    minute = _minute_stamp()
    limit = tokens_per_minute_limit()

    with transaction.atomic():
        if user is not None and getattr(user, "pk", None):
            if groq_calls_today(user) >= daily_groq_limit():
                raise GroqSkipped("user-daily-cap")
        bucket, _created = GroqMinuteBudget.objects.select_for_update().get_or_create(
            minute=minute,
            defaults={"tokens": 0},
        )
        if limit and bucket.tokens + estimate > limit:
            raise GroqSkipped("token-budget")
        bucket.tokens += estimate
        bucket.save(update_fields=["tokens"])
        if user is not None and getattr(user, "pk", None):
            GroqCallLog.objects.create(
                user=user,
                kind=(kind or "chat")[:32],
                tokens=estimate,
            )
        else:
            GroqCallLog.objects.create(
                user=None,
                kind=(kind or "anonymous")[:32],
                tokens=estimate,
            )
    return estimate
