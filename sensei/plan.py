"""Deterministic starter-plan templates from the Exercise library.

The LLM never writes these rows. Django builds the plan from the
intake answers and the hunter's training level. Accept is the only
path that creates quests or saves rest days.
"""

from datetime import datetime, time, timedelta

from django.db import transaction
from django.utils import timezone

from quests.models import Exercise, Quest, QuestExercise
from quests.workouts import seed_exercises

from .unlocks import evaluate_unlocks


PLAN_DAYS = 14
MOBILITY_TITLE = "10-minute mobility"
MOBILITY_MINUTES = 10
DEFAULT_TRAIN_TIME = time(18, 0)
DEFAULT_MOBILITY_TIME = time(7, 30)

LEVEL_BEGINNER = "beginner"
LEVEL_SOME = "some_experience"
LEVEL_REGULAR = "regular"
LEVEL_ALIASES = {
    "beginner": LEVEL_BEGINNER,
    "some experience": LEVEL_SOME,
    "some_experience": LEVEL_SOME,
    "some": LEVEL_SOME,
    "regular": LEVEL_REGULAR,
}

WORKOUT_DAYS_PER_WEEK = {
    LEVEL_BEGINNER: 3,
    LEVEL_SOME: 4,
    LEVEL_REGULAR: 4,
}
EXERCISES_PER_WORKOUT = {
    LEVEL_BEGINNER: 3,
    LEVEL_SOME: 4,
    LEVEL_REGULAR: 5,
}

# Fixed library slugs so the same level always yields the same session.
WORKOUT_TEMPLATES = {
    LEVEL_BEGINNER: (
        {
            "title": "Foundation workout",
            "slugs": ("push-up", "squat", "plank"),
        },
        {
            "title": "Foundation workout",
            "slugs": ("glute-bridge", "superman", "jumping-jacks"),
        },
        {
            "title": "Foundation workout",
            "slugs": ("reverse-lunge", "bench-dip", "plank"),
        },
    ),
    LEVEL_SOME: (
        {
            "title": "Training workout",
            "slugs": ("push-up", "squat", "inverted-towel-row", "plank"),
        },
        {
            "title": "Training workout",
            "slugs": ("pike-push-up", "reverse-lunge", "superman", "jumping-jacks"),
        },
        {
            "title": "Training workout",
            "slugs": ("bench-dip", "glute-bridge", "push-up", "plank"),
        },
        {
            "title": "Training workout",
            "slugs": ("squat", "inverted-towel-row", "burpee", "superman"),
        },
    ),
    LEVEL_REGULAR: (
        {
            "title": "Regular workout",
            "slugs": ("push-up", "pike-push-up", "squat", "inverted-towel-row", "plank"),
        },
        {
            "title": "Regular workout",
            "slugs": ("bench-dip", "reverse-lunge", "glute-bridge", "superman", "jumping-jacks"),
        },
        {
            "title": "Regular workout",
            "slugs": ("push-up", "squat", "burpee", "plank", "inverted-towel-row"),
        },
        {
            "title": "Regular workout",
            "slugs": ("pike-push-up", "reverse-lunge", "glute-bridge", "superman", "jumping-jacks"),
        },
    ),
}

WEEKDAY_NAMES = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
WEEKDAY_SHORT = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def normalize_level(raw):
    """Map intake text onto beginner / some_experience / regular."""

    text = str(raw or "").strip().lower().replace("-", " ")
    if text in LEVEL_ALIASES:
        return LEVEL_ALIASES[text]
    if "beginner" in text:
        return LEVEL_BEGINNER
    if "regular" in text:
        return LEVEL_REGULAR
    if "some" in text or "experience" in text:
        return LEVEL_SOME
    return LEVEL_BEGINNER


def parse_weekdays(text):
    """Return weekday ints named in free text or quick answers."""

    lowered = str(text or "").lower()
    found = []
    if "weekday" in lowered:
        return [0, 1, 2, 3, 4]
    if "every day" in lowered or "all week" in lowered:
        return [0, 1, 2, 3, 4, 5, 6]
    for index, name in enumerate(WEEKDAY_NAMES):
        short = WEEKDAY_SHORT[index]
        if name in lowered or re_word(short, lowered):
            found.append(index)
    return found


def re_word(token, text):
    """True when `token` appears as a whole word."""

    import re

    return bool(re.search(rf"\b{re.escape(token)}\b", text))


def parse_clock(text, fallback=DEFAULT_TRAIN_TIME):
    """Parse a training time from free text or a quick answer."""

    lowered = str(text or "").lower()
    if "morning" in lowered or "07:00" in lowered or "7:00" in lowered:
        return time(7, 0)
    if "midday" in lowered or "noon" in lowered or "12:00" in lowered:
        return time(12, 0)
    if "evening" in lowered or "18:00" in lowered or "6:00" in lowered:
        return time(18, 0)
    for fmt in ("%H:%M", "%H.%M"):
        for token in lowered.replace(",", " ").split():
            try:
                return datetime.strptime(token, fmt).time()
            except ValueError:
                continue
    return fallback


def parse_rest_days(schedule_text, rest_text=""):
    """Rest weekdays from the rest answer, or the complement of free days."""

    source = rest_text or schedule_text or ""
    lowered = f"{schedule_text} {rest_text}".lower()
    if "no rest" in lowered or re_word("none", lowered):
        return []
    if "rest" in source.lower():
        after_rest = source.lower().split("rest", 1)[1]
        named = parse_weekdays(after_rest)
        if named:
            return named
    if "sat" in lowered and "sun" in lowered and "rest" in lowered:
        return [5, 6]
    if "sunday" in lowered and "rest" in lowered:
        return [6]
    free = parse_weekdays(schedule_text)
    if free:
        return [day for day in range(7) if day not in free]
    return [6]


def training_weekdays_for(level, schedule_text, rest_days):
    """Pick 3 or 4 training weekdays from free days, skipping rest days."""

    needed = WORKOUT_DAYS_PER_WEEK[normalize_level(level)]
    rest = set(rest_days or [])
    free = [day for day in parse_weekdays(schedule_text) if day not in rest]
    if len(free) < needed:
        for day in range(7):
            if day not in rest and day not in free:
                free.append(day)
            if len(free) >= needed:
                break
    if len(free) < needed:
        for day in range(7):
            if day not in free:
                free.append(day)
            if len(free) >= needed:
                break
    return sorted(free[:needed])


def _exercise_rows(slugs):
    """Library rows for the template slugs, in template order."""

    seed_exercises()
    found = {
        exercise.slug: exercise
        for exercise in Exercise.objects.filter(slug__in=slugs)
    }
    rows = []
    for slug in slugs:
        exercise = found.get(slug)
        if exercise is None:
            continue
        rows.append(
            {
                "slug": exercise.slug,
                "name": exercise.name,
                "sets": exercise.default_sets,
                "reps": exercise.default_reps,
                "seconds": exercise.default_seconds,
            }
        )
    return rows


def build_starter_plan(answers, today=None):
    """Build a 14-day starter plan. Does not write quests or rest days."""

    today = today or timezone.localdate()
    level = normalize_level(answers.get("training_level"))
    schedule_text = answers.get("schedule") or answers.get("free_days_times") or ""
    rest_text = answers.get("rest_days") or ""
    rest_days = parse_rest_days(schedule_text, rest_text)
    train_days = training_weekdays_for(level, schedule_text, rest_days)
    train_time = parse_clock(schedule_text)
    templates = WORKOUT_TEMPLATES[level]
    quests = []
    workout_index = 0
    for offset in range(PLAN_DAYS):
        day = today + timedelta(days=offset)
        quests.append(
            {
                "title": MOBILITY_TITLE,
                "scheduled_date": day.isoformat(),
                "duration_minutes": MOBILITY_MINUTES,
                "category": Quest.ESSENTIAL,
                "is_workout": False,
                "anchor_time": DEFAULT_MOBILITY_TIME.strftime("%H:%M"),
                "exercises": [],
            }
        )
        if day.weekday() in rest_days:
            continue
        if day.weekday() not in train_days:
            continue
        template = templates[workout_index % len(templates)]
        workout_index += 1
        exercises = _exercise_rows(template["slugs"])
        quests.append(
            {
                "title": template["title"],
                "scheduled_date": day.isoformat(),
                "duration_minutes": 30 if level == LEVEL_BEGINNER else 40,
                "category": Quest.ESSENTIAL,
                "is_workout": True,
                "anchor_time": train_time.strftime("%H:%M"),
                "exercises": exercises,
            }
        )
    return {
        "level": level,
        "workout_days_per_week": WORKOUT_DAYS_PER_WEEK[level],
        "exercises_per_workout": EXERCISES_PER_WORKOUT[level],
        "training_weekdays": train_days,
        "rest_days": rest_days,
        "train_time": train_time.strftime("%H:%M"),
        "days": PLAN_DAYS,
        "quests": quests,
        "main_goal": (answers.get("main_goal") or "").strip(),
        "quit_reason": (answers.get("quit_reason") or "").strip(),
    }


def deterministic_plan_summary(plan):
    """Fallback summary when Groq cannot phrase the plan."""

    level = plan.get("level") or LEVEL_BEGINNER
    days = plan.get("workout_days_per_week") or 3
    goal = plan.get("main_goal") or "consistency"
    return (
        f"Starter plan for {goal}: {days} workout days each week at "
        f"{plan.get('train_time')}, {plan.get('exercises_per_workout')} library "
        f"exercises per session, and daily 10-minute mobility. Level: {level}."
    )


def _mid_sentence(text):
    """Lowercase the first letter so a quick answer can sit mid-sentence."""

    value = (text or "").strip()
    if not value:
        return ""
    return value[0].lower() + value[1:]


def deterministic_quit_line(quit_reason):
    """One deterministic line about the quit-reason."""

    reason = _mid_sentence((quit_reason or "")[:120])
    if not reason:
        return "Last time: the old plan did not hold. This plan is built to survive that."
    return f"Last time: {reason}. This plan is built to survive that."


@transaction.atomic
def apply_accepted_plan(user, plan):
    """Create the proposed quests and save rest days. Django only."""

    if not plan or not plan.get("quests"):
        return {"created": 0, "rest_days": []}

    rest_days = [int(day) for day in (plan.get("rest_days") or []) if 0 <= int(day) <= 6]
    profile = user.profile
    profile.rest_days = rest_days
    profile.save(update_fields=["rest_days"])

    created = 0
    for row in plan["quests"]:
        scheduled = datetime.strptime(row["scheduled_date"], "%Y-%m-%d").date()
        exists = Quest.objects.filter(
            user=user,
            title=row["title"],
            scheduled_date=scheduled,
        ).exists()
        if exists:
            continue
        last = (
            Quest.objects.filter(user=user, scheduled_date=scheduled)
            .order_by("-order")
            .first()
        )
        anchor = None
        if row.get("anchor_time"):
            anchor = datetime.strptime(row["anchor_time"], "%H:%M").time()
        quest = Quest.objects.create(
            user=user,
            title=row["title"][:200],
            scheduled_date=scheduled,
            duration_minutes=int(row.get("duration_minutes") or 30),
            category=row.get("category") or Quest.ESSENTIAL,
            is_workout=bool(row.get("is_workout")),
            anchor_time=anchor,
            start_time=anchor or time(9, 30),
            order=(last.order + 1) if last else 0,
        )
        if quest.is_workout:
            for index, item in enumerate(row.get("exercises") or []):
                exercise = Exercise.objects.filter(slug=item.get("slug")).first()
                if exercise is None:
                    continue
                QuestExercise.objects.create(
                    quest=quest,
                    exercise=exercise,
                    order=index,
                    sets=item.get("sets") or exercise.default_sets,
                    reps=item.get("reps"),
                    seconds=item.get("seconds"),
                )
        created += 1
    evaluate_unlocks(user)
    return {"created": created, "rest_days": rest_days}
