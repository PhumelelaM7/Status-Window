"""Logged-out welcome copy and template context.

Opening lines stay scripted so the first paint never waits on Groq.
Live chat after that uses the shared persona and anonymous caps.
"""

from .persona import CULTIVATION_LINE

SYSTEM_DETECT = "[ SYSTEM ] An unregistered presence detected."

WELCOME_DIALOGUE = (
    {
        "speaker": "SYSTEM",
        "text": SYSTEM_DETECT,
    },
    {
        "speaker": "MITOSHI",
        "text": (
            f"I am Mitoshi. {CULTIVATION_LINE} Ask me what this System is, "
            "then register to begin your training."
        ),
    },
)

SIGNUP_GUIDANCE = (
    "Choose a hunter name the System can record.",
    "Set a password only you know, then confirm it.",
)

LOGIN_GUIDANCE = (
    "State your hunter name and password.",
    "The System will reopen your path from where you left it.",
)


def welcome_context(thread=None, turns_remaining=None):
    """Template context for the logged-out Mitoshi welcome."""

    return {
        "system_detect": SYSTEM_DETECT,
        "welcome_dialogue": WELCOME_DIALOGUE,
        "signup_guidance": SIGNUP_GUIDANCE,
        "login_guidance": LOGIN_GUIDANCE,
        "anon_thread": thread or [],
        "anon_turns_remaining": turns_remaining,
    }
