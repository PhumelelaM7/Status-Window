"""Template context for Penalty Zone banners and unlock state."""

from .briefing import consume_morning_briefing
from .returning import consume_return_notice
from .services import get_active_restriction
from .unlocks import consume_unlock_announcements, unlock_progress, unlock_snapshot
from .welcome import LOGIN_GUIDANCE, SIGNUP_GUIDANCE


def penalty_zone(request):
    """Expose the active restriction to every template, if any."""

    restriction = None
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        restriction = get_active_restriction(user)
    return {
        "penalty_restriction": restriction,
        "penalty_zone_active": restriction is not None,
    }


def feature_unlocks(request):
    """Expose unlock flags, progress, and one-time notices."""

    user = getattr(request, "user", None)
    empty = {
        "unlocks": {
            "step": 0,
            "today": False,
            "goals": False,
            "focus": False,
            "mind_training": False,
            "extras": False,
            "status_basics": False,
            "sensei": False,
            "hall_of_thoth": False,
        },
        "unlock_progress": None,
        "unlock_notices": [],
        "signup_guidance": SIGNUP_GUIDANCE,
        "login_guidance": LOGIN_GUIDANCE,
        "return_notice": None,
        "morning_briefing": None,
    }
    if user is None or not user.is_authenticated:
        return empty

    notices = consume_unlock_announcements(user)
    return_notice = consume_return_notice(request)
    morning_briefing = consume_morning_briefing(
        request,
        return_notice=return_notice,
    )
    # One System window per load: fold welcome-back into the briefing.
    if morning_briefing is not None:
        return_notice = None
    return {
        "unlocks": unlock_snapshot(user),
        "unlock_progress": unlock_progress(user),
        "unlock_notices": notices,
        "signup_guidance": SIGNUP_GUIDANCE,
        "login_guidance": LOGIN_GUIDANCE,
        "return_notice": return_notice,
        "morning_briefing": morning_briefing,
    }
