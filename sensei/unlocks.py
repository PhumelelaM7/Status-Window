"""Deterministic Mitoshi feature-unlock ladder.

Only Django writes UnlockState. Groq/Mitoshi replies may mention
the next step, but they cannot raise `step` or open a locked page.
"""

from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect

from goals.models import Goal
from quests.models import Quest

from .models import GoalJudgment, SenseiMessage, UnlockState


# Ladder rungs. Step 0 is Mitoshi + Status basics only.
STEP_SENSEI = 0
STEP_DAILY_QUESTS = 1
STEP_GOALS = 2
STEP_FOCUS = 3
STEP_EXTRAS = 4

FEATURE_TODAY = "today"
FEATURE_GOALS = "goals"
FEATURE_FOCUS = "focus"
FEATURE_MIND_TRAINING = "mind_training"
FEATURE_EXTRAS = "extras"
FEATURE_STATUS_BASICS = "status_basics"
FEATURE_SENSEI = "sensei"

FEATURE_STEP = {
    FEATURE_SENSEI: STEP_SENSEI,
    FEATURE_STATUS_BASICS: STEP_SENSEI,
    FEATURE_TODAY: STEP_DAILY_QUESTS,
    FEATURE_GOALS: STEP_GOALS,
    FEATURE_FOCUS: STEP_FOCUS,
    FEATURE_MIND_TRAINING: STEP_FOCUS,
    FEATURE_EXTRAS: STEP_EXTRAS,
}

UNLOCK_NOTICES = {
    STEP_DAILY_QUESTS: "[ SYSTEM ] New feature unlocked: DAILY QUESTS",
    STEP_GOALS: "[ SYSTEM ] New feature unlocked: GOALS",
    STEP_FOCUS: "[ SYSTEM ] New feature unlocked: FOCUS MODE AND MIND TRAINING",
    STEP_EXTRAS: "[ SYSTEM ] New feature unlocked: REPORT, STATUS RANK, DAY NOTES",
}

LOCK_MESSAGES = {
    FEATURE_TODAY: "[ LOCKED ] Speak with Mitoshi to open Daily Quests.",
    FEATURE_GOALS: "[ LOCKED ] Create your first quest to open Goals.",
    FEATURE_FOCUS: "[ LOCKED ] Create your first goal to open Focus mode.",
    FEATURE_MIND_TRAINING: (
        "[ LOCKED ] Create your first goal to open Mind Training."
    ),
    FEATURE_EXTRAS: (
        "[ LOCKED ] Submit a judgment to Mitoshi to open Report, "
        "Status rank, and day notes."
    ),
}

NEXT_STEP_HINTS = {
    STEP_SENSEI: (
        "Speak with me first. Send a message and the System will open Daily Quests."
    ),
    STEP_DAILY_QUESTS: (
        "Daily Quests are open. Create your first quest on TODAY, "
        "or confirm a quest I propose, to open Goals."
    ),
    STEP_GOALS: (
        "Goals are open. Create your first goal to open Focus mode "
        "and Mind Training."
    ),
    STEP_FOCUS: (
        "Focus mode and Mind Training are open. Submit a judgment "
        "with proof to open Report, Status rank, and day notes."
    ),
    STEP_EXTRAS: (
        "The System is fully open. Continue the path, hunter."
    ),
}

PROGRESS_LABELS = (
    (STEP_SENSEI, "MITOSHI", "Speak with Mitoshi"),
    (STEP_DAILY_QUESTS, "DAILY QUESTS", "Send Mitoshi a first message"),
    (STEP_GOALS, "GOALS", "Create your first quest"),
    (STEP_FOCUS, "FOCUS MODE", "Create your first goal"),
    (STEP_EXTRAS, "SYSTEM EXTRAS", "Submit a first judgment"),
)


def compute_step_from_data(user):
    """Highest ladder rung already earned by this user's real rows.

    A first user-role Sensei message opens Daily Quests. Any quest
    opens Goals. Any goal opens Focus. Any judgment opens extras.
    Later rungs imply the earlier ones so an existing hunter is
    never locked out of a feature their data already proves.
    """

    step = STEP_SENSEI
    if SenseiMessage.objects.filter(
        user=user, role=SenseiMessage.ROLE_USER
    ).exists():
        step = max(step, STEP_DAILY_QUESTS)
    if Quest.objects.filter(user=user).exists():
        step = max(step, STEP_GOALS)
    if Goal.objects.filter(user=user).exists():
        step = max(step, STEP_FOCUS)
    if GoalJudgment.objects.filter(user=user).exists():
        step = max(step, STEP_EXTRAS)
    return step


def get_or_create_unlock_state(user):
    """Return this user's UnlockState, creating a fresh step-0 row."""

    state, _created = UnlockState.objects.get_or_create(user=user)
    return state


def evaluate_unlocks(user):
    """Raise the persisted step from real data. Never lowers it.

    Returns the UnlockState after evaluation. Newly reached rungs
    stay pending until consume_unlock_announcements() shows them.
    """

    state = get_or_create_unlock_state(user)
    computed = compute_step_from_data(user)
    if computed > state.step:
        state.step = computed
        state.save(update_fields=["step", "updated_at"])
    return state


def grant_full_unlock(user, grandfathered=False):
    """Open every feature. Used by the data migration and tests."""

    state = get_or_create_unlock_state(user)
    state.step = STEP_EXTRAS
    state.announced_step = STEP_EXTRAS
    state.grandfathered = grandfathered
    state.save(
        update_fields=["step", "announced_step", "grandfathered", "updated_at"]
    )
    return state


def feature_unlocked(user, feature):
    """True when Django has confirmed the rung that owns `feature`."""

    needed = FEATURE_STEP.get(feature, STEP_EXTRAS)
    state = evaluate_unlocks(user)
    return state.step >= needed


def lock_message_for(feature):
    """HUD copy shown when a locked page redirects to Mitoshi."""

    return LOCK_MESSAGES.get(
        feature,
        "[ LOCKED ] Speak with Mitoshi to open the rest of the System.",
    )


def next_step_hint(user):
    """In-character pointer to the next real action, or the finish line."""

    state = evaluate_unlocks(user)
    return NEXT_STEP_HINTS.get(state.step, NEXT_STEP_HINTS[STEP_EXTRAS])


def unlock_progress(user):
    """Rows for the Sensei HUD progress list."""

    state = evaluate_unlocks(user)
    rows = []
    for step, label, requirement in PROGRESS_LABELS:
        rows.append(
            {
                "step": step,
                "label": label,
                "requirement": requirement,
                "unlocked": state.step >= step,
                "current": state.step == step,
            }
        )
    return {
        "step": state.step,
        "rows": rows,
        "next_hint": NEXT_STEP_HINTS.get(state.step, NEXT_STEP_HINTS[STEP_EXTRAS]),
        "complete": state.step >= STEP_EXTRAS,
        "show_awakening": state.step == STEP_SENSEI,
    }


def consume_unlock_announcements(user):
    """Return one-time system notices for newly reached rungs."""

    state = evaluate_unlocks(user)
    notices = []
    if state.step > state.announced_step:
        for step in range(state.announced_step + 1, state.step + 1):
            notice = UNLOCK_NOTICES.get(step)
            if notice:
                notices.append(notice)
        state.announced_step = state.step
        state.save(update_fields=["announced_step", "updated_at"])
    return notices


def unlock_snapshot(user):
    """Template-friendly flags for nav locks and gated extras."""

    state = evaluate_unlocks(user)
    return {
        "step": state.step,
        "today": state.step >= STEP_DAILY_QUESTS,
        "goals": state.step >= STEP_GOALS,
        "focus": state.step >= STEP_FOCUS,
        "mind_training": state.step >= STEP_FOCUS,
        "extras": state.step >= STEP_EXTRAS,
        "status_basics": True,
        "sensei": True,
        "hall_of_thoth": _hall_of_thoth_open(user),
    }


def _hall_of_thoth_open(user):
    """Hall of Thoth appears after the first audience. Grandfathered hunters wait too."""

    from .models import ThothAudience

    return ThothAudience.objects.filter(user=user).exists()


def append_next_step_guidance(user, reply):
    """Add the deterministic next-step line to a Mitoshi reply.

    The extra sentence is chosen by Django from UnlockState. The
    model's own wording cannot change the ladder.
    """

    hint = next_step_hint(user)
    text = (reply or "").strip()
    if hint and hint not in text:
        if text:
            return f"{text} {hint}"
        return hint
    return text


def require_feature(feature):
    """Redirect locked hunters to Mitoshi with a HUD lock message.

    Server-side only. Hiding a nav link is not enough: a typed URL
    still hits this decorator and never renders the locked view.
    """

    def decorator(view_func):
        @wraps(view_func)
        @login_required
        def _wrapped(request, *args, **kwargs):
            if not feature_unlocked(request.user, feature):
                messages.error(request, lock_message_for(feature))
                return redirect("sensei_hud")
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator
