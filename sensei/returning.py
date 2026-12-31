"""Deterministic welcome-back notice for returning hunters.

The login signal stores a session flag and the previous last_login
value before Django overwrites it. The first page after login
builds a short System notice from real hunter data. No Groq call.
"""

from datetime import datetime

from django.contrib.auth.models import update_last_login
from django.contrib.auth.signals import user_logged_in
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from quests.models import DaySchedule, Quest
from quests.scheduling import compute_streak

from .services import get_active_restriction


SESSION_PENDING = "return_notice_pending"
SESSION_PREV_LOGIN = "return_notice_prev_login"


def connect_return_notice_signals():
    """Capture previous last_login, then let Django update it."""

    # Django connects update_last_login with this dispatch_uid.
    # Disconnect by uid so we can read the previous last_login first.
    user_logged_in.disconnect(dispatch_uid="update_last_login")
    user_logged_in.connect(
        remember_return_login,
        dispatch_uid="sensei_return_notice",
    )
    user_logged_in.connect(
        update_last_login,
        dispatch_uid="update_last_login",
    )


def remember_return_login(sender, request, user, **kwargs):
    """Set a one-shot session flag after a returning hunter logs in.

    First-ever login, including the auto-login after registration,
    has no previous last_login and does not raise the notice.
    """

    if request is None:
        return

    previous = user.last_login
    if previous is None:
        request.session.pop(SESSION_PENDING, None)
        request.session.pop(SESSION_PREV_LOGIN, None)
        return

    request.session[SESSION_PENDING] = True
    request.session[SESSION_PREV_LOGIN] = previous.isoformat()
    request.session.modified = True


def _parse_previous_login(raw):
    """Turn the stored ISO timestamp back into an aware datetime."""

    if not raw:
        return None
    parsed = parse_datetime(str(raw))
    if parsed is None:
        try:
            parsed = datetime.fromisoformat(str(raw))
        except ValueError:
            return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


def days_away(previous_login, today=None):
    """Whole local days between the previous login date and today."""

    if previous_login is None:
        return 0
    today = today or timezone.localdate()
    previous_date = timezone.localtime(previous_login).date()
    return max(0, (today - previous_date).days)


def away_label(days):
    """Phone-friendly away duration for the System notice."""

    if days <= 0:
        return "SAME DAY"
    if days == 1:
        return "1 DAY"
    return f"{days} DAYS"


def mitoshi_return_line(days, penalty_active):
    """Short Mitoshi line chosen from away time and Penalty Zone."""

    if penalty_active:
        return (
            "The Penalty Zone is still open, hunter. "
            "Clear the Recovery Quest before you continue."
        )
    if days >= 3:
        return (
            "You have been away too long, hunter. "
            "Cultivation needs consistency. Return to the work."
        )
    if days >= 1:
        return (
            "A short absence, hunter. "
            "Step back onto the path and keep the day moving."
        )
    return "Same day return, hunter. Hold the line and finish what remains."


def quest_status_line(user, today=None):
    """Today's remaining and completed quest counts for this hunter."""

    today = today or timezone.localdate()
    quests = Quest.objects.filter(
        user=user,
        scheduled_date=today,
        is_enabled=True,
    )
    done = quests.filter(is_completed=True).count()
    remaining = quests.filter(is_completed=False, is_failed=False).count()
    if done == 0 and remaining == 0:
        return "No quests set for today."
    if remaining == 0:
        return f"Today's quests are done. {done} complete."
    if remaining == 1:
        return f"1 quest remains. {done} done."
    return f"{remaining} quests remain. {done} done."


def current_streak(user, today=None):
    """Current cleared-day streak, matching Today and Status."""

    today = today or timezone.localdate()
    cleared = set(
        DaySchedule.objects.filter(user=user, is_cleared=True).values_list(
            "date", flat=True
        )
    )
    return compute_streak(cleared, today)


def build_return_notice(user, previous_login):
    """Build the deterministic welcome-back payload from real data."""

    today = timezone.localdate()
    days = days_away(previous_login, today)
    restriction = get_active_restriction(user)
    profile = user.profile
    profile.refresh_from_db()
    penalty_active = restriction is not None
    return {
        "system_line": f"[ SYSTEM ] Hunter {user.username} has returned.",
        "rank": profile.rank,
        "level": profile.level,
        "away_label": away_label(days),
        "days_away": days,
        "quest_line": quest_status_line(user, today),
        "streak": current_streak(user, today),
        "penalty_active": penalty_active,
        "mitoshi_line": mitoshi_return_line(days, penalty_active),
    }


def consume_return_notice(request):
    """Return the notice once, then clear the session flag."""

    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return None
    if not request.session.pop(SESSION_PENDING, False):
        return None
    previous = _parse_previous_login(request.session.pop(SESSION_PREV_LOGIN, None))
    request.session.modified = True
    if previous is None:
        return None
    return build_return_notice(user, previous)
