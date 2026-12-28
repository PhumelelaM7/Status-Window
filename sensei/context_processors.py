"""Template context for Penalty Zone banners across the HUD."""

from .services import get_active_restriction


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
