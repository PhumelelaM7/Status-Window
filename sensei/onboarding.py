"""New-member intake: four questions, one per turn, then a proposed plan.

Answers live on OnboardingProfile. Plan generation is deterministic.
The LLM may phrase the summary and one quit-reason line. It never
writes quests, rest days, or the OnboardingProfile row.
"""

from django.utils import timezone

from quests.models import Quest

from .models import OnboardingProfile
from .plan import (
    LEVEL_BEGINNER,
    build_starter_plan,
    deterministic_plan_summary,
    deterministic_quit_line,
    normalize_level,
)


QUESTION_GOAL = 1
QUESTION_LEVEL = 2
QUESTION_SCHEDULE = 3
QUESTION_QUIT = 4

QUESTIONS = {
    QUESTION_GOAL: {
        "key": "main_goal",
        "prompt": "What is the main goal, hunter?",
        "quick_answers": (
            "Train consistently",
            "Lose fat and get stronger",
            "Build a daily habit",
            "Finish a personal goal",
        ),
    },
    QUESTION_LEVEL: {
        "key": "training_level",
        "prompt": "What is your current training level?",
        "quick_answers": (
            "Beginner",
            "Some experience",
            "Regular",
        ),
    },
    QUESTION_SCHEDULE: {
        "key": "schedule",
        "prompt": "Which days and times are you free to train, and which days are rest days?",
        "quick_answers": (
            "Weekdays at 18:00, rest Saturday and Sunday",
            "Mon Wed Fri at 07:00, rest Sunday",
            "Tue Thu Sat at 12:00, rest Sunday",
            "Weekdays at 07:00, rest Saturday and Sunday",
        ),
    },
    QUESTION_QUIT: {
        "key": "quit_reason",
        "prompt": "What made you quit before?",
        "quick_answers": (
            "The plan was too hard",
            "I missed a few days and stopped",
            "No clear schedule",
            "I got bored",
        ),
    },
}


def get_or_create_onboarding(user):
    """Return this hunter's OnboardingProfile, creating a pending row."""

    profile, _created = OnboardingProfile.objects.get_or_create(user=user)
    return profile


def needs_intake(user):
    """True for a new member with no quests who has not finished or skipped."""

    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if Quest.objects.filter(user=user).exists():
        profile = OnboardingProfile.objects.filter(user=user).first()
        if profile is None:
            return False
        return profile.status in {
            OnboardingProfile.STATUS_PENDING,
            OnboardingProfile.STATUS_PROPOSED,
        }
    profile = OnboardingProfile.objects.filter(user=user).first()
    if profile is None:
        return True
    return profile.status in {
        OnboardingProfile.STATUS_PENDING,
        OnboardingProfile.STATUS_PROPOSED,
    }


def current_question_payload(profile):
    """The single intake question the hunter should see now."""

    step = int(profile.current_question or QUESTION_GOAL)
    if step < QUESTION_GOAL:
        step = QUESTION_GOAL
    if step > QUESTION_QUIT:
        step = QUESTION_QUIT
    question = QUESTIONS[step]
    return {
        "step": step,
        "total": 4,
        "key": question["key"],
        "prompt": question["prompt"],
        "quick_answers": question["quick_answers"],
    }


def save_answer(user, answer):
    """Store one intake answer and advance one question."""

    profile = get_or_create_onboarding(user)
    if profile.status == OnboardingProfile.STATUS_SKIPPED:
        profile.status = OnboardingProfile.STATUS_PENDING
    text = (answer or "").strip()
    if not text:
        raise ValueError("Answer text is required.")
    step = int(profile.current_question or QUESTION_GOAL)
    question = QUESTIONS.get(step) or QUESTIONS[QUESTION_GOAL]
    if question["key"] == "training_level":
        text = normalize_level(text)
    setattr(profile, question["key"] if question["key"] != "schedule" else "free_days_times", text[:500])
    if question["key"] == "schedule":
        profile.rest_days_text = text[:500]
    if step >= QUESTION_QUIT:
        profile.current_question = QUESTION_QUIT
        profile.status = OnboardingProfile.STATUS_PROPOSED
        profile.save()
        propose_plan(user, profile)
        profile.refresh_from_db()
        return profile
    profile.current_question = step + 1
    profile.status = OnboardingProfile.STATUS_PENDING
    profile.save()
    return profile


def skip_intake(user):
    """Allow the hunter to skip intake. Creates no quests."""

    profile = get_or_create_onboarding(user)
    profile.status = OnboardingProfile.STATUS_SKIPPED
    profile.proposed_plan = None
    profile.plan_summary = ""
    profile.quit_line = ""
    profile.save()
    return profile


def redo_intake(user):
    """Reset intake so the hunter can answer the four questions again."""

    profile = get_or_create_onboarding(user)
    profile.main_goal = ""
    profile.training_level = ""
    profile.free_days_times = ""
    profile.rest_days_text = ""
    profile.quit_reason = ""
    profile.current_question = QUESTION_GOAL
    profile.status = OnboardingProfile.STATUS_PENDING
    profile.proposed_plan = None
    profile.plan_summary = ""
    profile.quit_line = ""
    profile.updated_at = timezone.now()
    profile.save()
    return profile


def answers_from_profile(profile):
    """Plain answer dict for plan generation."""

    return {
        "main_goal": profile.main_goal,
        "training_level": profile.training_level or LEVEL_BEGINNER,
        "schedule": profile.free_days_times,
        "free_days_times": profile.free_days_times,
        "rest_days": profile.rest_days_text,
        "quit_reason": profile.quit_reason,
    }


def _phrase_plan(plan, user=None):
    """Ask Groq only to phrase the summary and quit-reason line."""

    from .client import call_groq, groq_api_key

    fallback_summary = deterministic_plan_summary(plan)
    fallback_quit = deterministic_quit_line(plan.get("quit_reason"))
    if not groq_api_key():
        return fallback_summary, fallback_quit
    prompt = [
        {
            "role": "system",
            "content": (
                "You are Mitoshi. Phrase a starter-plan summary in 1 or 2 short "
                "sentences, then one quit-reason line in this form: "
                "'Last time: <reason with a lowercase first letter>. "
                "This plan is built to survive that.' Do not invent "
                "exercises, days, or times. Return ONLY JSON of the form "
                '{"summary": str, "quit_line": str}.'
            ),
        },
        {
            "role": "user",
            "content": (
                f"Plan: {fallback_summary} Quit reason: {plan.get('quit_reason') or 'none'}."
            ),
        },
    ]
    try:
        import json

        raw = call_groq(prompt, max_tokens=180, user=user, kind="onboarding")
        data = json.loads(raw)
        summary = str(data.get("summary") or "").strip() or fallback_summary
        quit_line = str(data.get("quit_line") or "").strip() or fallback_quit
        return summary[:400], quit_line[:240]
    except Exception:
        return fallback_summary, fallback_quit


def propose_plan(user, profile=None):
    """Build and store a proposed plan. Creates no quests."""

    profile = profile or get_or_create_onboarding(user)
    plan = build_starter_plan(answers_from_profile(profile))
    summary, quit_line = _phrase_plan(plan, user=user)
    profile.proposed_plan = plan
    profile.plan_summary = summary
    profile.quit_line = quit_line
    profile.status = OnboardingProfile.STATUS_PROPOSED
    profile.save()
    return profile


def accept_plan(user):
    """Create quests and rest days from the stored proposal."""

    from .plan import apply_accepted_plan

    profile = get_or_create_onboarding(user)
    if profile.status != OnboardingProfile.STATUS_PROPOSED or not profile.proposed_plan:
        raise ValueError("No proposed plan to accept.")
    result = apply_accepted_plan(user, profile.proposed_plan)
    profile.status = OnboardingProfile.STATUS_ACCEPTED
    profile.save(update_fields=["status", "updated_at"])
    return result


def adjust_plan(user):
    """Go back from the proposal to the last intake question."""

    profile = get_or_create_onboarding(user)
    profile.status = OnboardingProfile.STATUS_PENDING
    profile.current_question = QUESTION_QUIT
    profile.proposed_plan = None
    profile.plan_summary = ""
    profile.quit_line = ""
    profile.save()
    return profile


def intake_context(user):
    """Template context for the HUD intake or plan card."""

    if not needs_intake(user):
        return {
            "show_intake": False,
            "show_plan": False,
            "intake_question": None,
            "onboarding": None,
        }
    profile = get_or_create_onboarding(user)
    show_plan = profile.status == OnboardingProfile.STATUS_PROPOSED and profile.proposed_plan
    return {
        "show_intake": not show_plan,
        "show_plan": bool(show_plan),
        "intake_question": None if show_plan else current_question_payload(profile),
        "onboarding": profile,
    }
