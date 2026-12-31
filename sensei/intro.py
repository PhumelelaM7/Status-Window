"""First-visit System notification sequence for anonymous hunters.

The overlay is a one-time gate in front of the logged-out Mitoshi
welcome. A long-lived cookie records that the visitor already saw
it, skipped it, or answered YES or NO. Login and signed-in pages
never show it. ``?intro=1`` forces a replay for testing.
"""

INTRO_COOKIE = "sw_intro_seen"
INTRO_QUERY = "intro"

INTRO_QUEST = '[Hidden Trial: "Courage to Begin"]'
INTRO_QUALIFIED = "You have been found worthy to become a Hunter."
INTRO_ACCEPT = "Will you accept?"
INTRO_CLOSE = (
    "The System will seal itself in 10 seconds if you choose not to accept."
)
INTRO_HEADER = "[ SYSTEM ]"


def should_show_intro(request):
    """True when an anonymous visitor should see the System intro.

    Authenticated hunters never see it. A set ``sw_intro_seen``
    cookie skips it on later visits. ``?intro=1`` forces it even
    when that cookie is already present.
    """

    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        return False
    if request.GET.get(INTRO_QUERY) == "1":
        return True
    return request.COOKIES.get(INTRO_COOKIE) != "1"
