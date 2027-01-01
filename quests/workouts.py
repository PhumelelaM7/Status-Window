"""Workout helpers: library seed data, streaks, daily anchor, and missed-session stakes.

Views and Sensei services call these functions. They stay free of
request objects so tests can drive them with dates and users.
"""

from datetime import time, timedelta

from django.utils import timezone

from .models import DaySchedule, Exercise, Quest, QuestExercise
from .scheduling import compute_schedule, quest_end_datetime


NO_TRAINING_PROMPT = "[ SYSTEM ] No training logged for today"
REST_DAY_PROMPT = "[ SYSTEM ] Rest day. Recover, hunter."
REST_DAY_BRIEFING = "Rest day"
MOBILITY_SLUG = "mobility-flow"
MOBILITY_QUEST_TITLE = "Mobility flow"

# Shared library. The data migration writes these rows; tests
# assert the same names and the Push-up image path.
EXERCISE_SEED = (
    {
        "name": "Push-up",
        "slug": "push-up",
        "category": Exercise.PUSH,
        "primary_muscles": "chest, triceps, shoulders",
        "default_sets": 3,
        "default_reps": 10,
        "default_seconds": None,
        "rest_seconds": 60,
        "form_tips": (
            "Keep a straight line from head to heels.\n"
            "Lower until the chest is close to the floor.\n"
            "Press the floor away without shrugging."
        ),
        "image_path": "img/exercises/push-up.jpg",
    },
    {
        "name": "Pike push-up",
        "slug": "pike-push-up",
        "category": Exercise.PUSH,
        "primary_muscles": "shoulders, triceps",
        "default_sets": 3,
        "default_reps": 8,
        "default_seconds": None,
        "rest_seconds": 60,
        "form_tips": (
            "Hips high, head between the arms.\n"
            "Lower the crown toward the floor.\n"
            "Press back up without collapsing the pike."
        ),
        "image_path": "",
    },
    {
        "name": "Bench dip",
        "slug": "bench-dip",
        "category": Exercise.PUSH,
        "primary_muscles": "triceps, chest",
        "default_sets": 3,
        "default_reps": 10,
        "default_seconds": None,
        "rest_seconds": 60,
        "form_tips": (
            "Hands on the bench, fingers forward.\n"
            "Lower until the upper arms are near parallel.\n"
            "Keep the shoulders down, away from the ears."
        ),
        "image_path": "",
    },
    {
        "name": "Squat",
        "slug": "squat",
        "category": Exercise.LEGS,
        "primary_muscles": "quads, glutes",
        "default_sets": 3,
        "default_reps": 12,
        "default_seconds": None,
        "rest_seconds": 60,
        "form_tips": (
            "Feet about shoulder width, toes slightly out.\n"
            "Sit the hips back and down, chest tall.\n"
            "Drive through the whole foot to stand."
        ),
        "image_path": "",
    },
    {
        "name": "Reverse lunge",
        "slug": "reverse-lunge",
        "category": Exercise.LEGS,
        "primary_muscles": "quads, glutes",
        "default_sets": 3,
        "default_reps": 8,
        "default_seconds": None,
        "rest_seconds": 60,
        "form_tips": (
            "Step back and drop the rear knee toward the floor.\n"
            "Keep the front heel planted.\n"
            "Push through the front foot to return."
        ),
        "image_path": "",
    },
    {
        "name": "Glute bridge",
        "slug": "glute-bridge",
        "category": Exercise.LEGS,
        "primary_muscles": "glutes, hamstrings",
        "default_sets": 3,
        "default_reps": 12,
        "default_seconds": None,
        "rest_seconds": 45,
        "form_tips": (
            "Lie on the back, feet flat, knees bent.\n"
            "Drive the hips up until the body is a straight line.\n"
            "Squeeze the glutes at the top, then lower with control."
        ),
        "image_path": "",
    },
    {
        "name": "Inverted/towel row",
        "slug": "inverted-towel-row",
        "category": Exercise.PULL,
        "primary_muscles": "back, biceps",
        "default_sets": 3,
        "default_reps": 8,
        "default_seconds": None,
        "rest_seconds": 60,
        "form_tips": (
            "Hold a towel around a sturdy post or use a low bar.\n"
            "Keep the body straight as you pull the chest in.\n"
            "Lower with control; do not shrug."
        ),
        "image_path": "",
    },
    {
        "name": "Superman",
        "slug": "superman",
        "category": Exercise.PULL,
        "primary_muscles": "lower back, glutes",
        "default_sets": 3,
        "default_reps": 10,
        "default_seconds": None,
        "rest_seconds": 45,
        "form_tips": (
            "Lie face down, arms and legs long.\n"
            "Lift the chest and thighs a few inches.\n"
            "Hold briefly, then lower without jerking."
        ),
        "image_path": "",
    },
    {
        "name": "Plank",
        "slug": "plank",
        "category": Exercise.CORE,
        "primary_muscles": "core, shoulders",
        "default_sets": 3,
        "default_reps": None,
        "default_seconds": 30,
        "rest_seconds": 45,
        "form_tips": (
            "Elbows under the shoulders, body in one line.\n"
            "Brace the belly as if preparing for a tap.\n"
            "Do not let the hips sag or pike."
        ),
        "image_path": "",
    },
    {
        "name": "Mobility flow",
        "slug": MOBILITY_SLUG,
        "category": Exercise.MOBILITY,
        "primary_muscles": "hips, spine, shoulders",
        "default_sets": 1,
        "default_reps": None,
        "default_seconds": 300,
        "rest_seconds": 0,
        "form_tips": (
            "Move slowly through the hips, spine, and shoulders.\n"
            "Breathe out as you ease into each shape.\n"
            "Stop if a joint feels sharp pain."
        ),
        "image_path": "",
    },
    {
        "name": "Jumping jacks",
        "slug": "jumping-jacks",
        "category": Exercise.CARDIO,
        "primary_muscles": "full body",
        "default_sets": 3,
        "default_reps": None,
        "default_seconds": 30,
        "rest_seconds": 30,
        "form_tips": (
            "Land softly on the balls of the feet.\n"
            "Keep a steady rhythm rather than rushing.\n"
            "Swing the arms fully overhead."
        ),
        "image_path": "",
    },
    {
        "name": "Burpee",
        "slug": "burpee",
        "category": Exercise.CARDIO,
        "primary_muscles": "full body",
        "default_sets": 3,
        "default_reps": 8,
        "default_seconds": None,
        "rest_seconds": 60,
        "form_tips": (
            "Drop to a plank, chest close to the floor.\n"
            "Jump the feet in, then stand or hop.\n"
            "Keep the spine long on the way down."
        ),
        "image_path": "",
    },
)


def seed_exercises(exercise_model=None):
    """Create or update the 12 library exercises. Safe to run twice."""

    model = exercise_model or Exercise
    created = 0
    for row in EXERCISE_SEED:
        _obj, was_created = model.objects.update_or_create(
            slug=row["slug"],
            defaults={key: value for key, value in row.items() if key != "slug"},
        )
        if was_created:
            created += 1
    return created


def today_workout_quests(user, today=None):
    """Enabled workout quests scheduled for this local day."""

    today = today or timezone.localdate()
    return Quest.objects.filter(
        user=user,
        scheduled_date=today,
        is_workout=True,
        is_enabled=True,
    ).order_by("order", "id")


def has_workout_quest_today(user, today=None):
    """True when today already has at least one workout quest."""

    return today_workout_quests(user, today).exists()


def completed_workout_dates(user):
    """Local dates that hold at least one completed workout quest."""

    return set(
        Quest.objects.filter(
            user=user,
            is_workout=True,
            is_completed=True,
        ).values_list("scheduled_date", flat=True)
    )


def rest_weekdays_for(user):
    """Configured rest weekdays for this hunter, or an empty set."""

    profile = getattr(user, "profile", None)
    if profile is None:
        return set()
    return profile.rest_weekday_set()


def is_rest_day(user, day=None):
    """True when the local date is one of this hunter's rest days."""

    day = day or timezone.localdate()
    return day.weekday() in rest_weekdays_for(user)


def compute_workout_streak(completed_dates, today, rest_weekdays=None):
    """Consecutive local days with a completed workout.

    Rest days are skipped: they neither break nor extend the streak.
    A completed workout on a rest day still counts. If today is an
    open training day, the streak still counts back from yesterday
    so a morning briefing can show a live run.
    """

    dates = set(completed_dates or [])
    rest = {int(day) for day in (rest_weekdays or [])}
    if today in dates or today.weekday() in rest:
        cursor = today
    else:
        cursor = today - timedelta(days=1)
    streak = 0
    # Cap the walk so a hunter who marks every weekday as rest
    # cannot loop forever when no workout has been logged.
    for _ in range(4000):
        if cursor in dates:
            streak += 1
            cursor -= timedelta(days=1)
            continue
        if cursor.weekday() in rest:
            cursor -= timedelta(days=1)
            continue
        break
    return streak


def workout_streak_for(user, today=None):
    """Current workout streak for this hunter."""

    today = today or timezone.localdate()
    return compute_workout_streak(
        completed_workout_dates(user),
        today,
        rest_weekdays_for(user),
    )


def workouts_in_last_days(user, days=7, today=None):
    """Completed workout quests in the last `days` local days, including today."""

    today = today or timezone.localdate()
    start = today - timedelta(days=days - 1)
    return Quest.objects.filter(
        user=user,
        is_workout=True,
        is_completed=True,
        scheduled_date__gte=start,
        scheduled_date__lte=today,
    ).count()


def _day_start_time(user, day):
    """Schedule start for a date, or the default 09:30."""

    schedule = DaySchedule.objects.filter(user=user, date=day).first()
    if schedule is None:
        return time(9, 30)
    return schedule.start_time


def workout_start_time(quest):
    """Computed start clock time for a workout quest."""

    siblings = Quest.objects.filter(
        user=quest.user,
        scheduled_date=quest.scheduled_date,
        category=quest.category,
    )
    start_time = _day_start_time(quest.user, quest.scheduled_date)
    for row in compute_schedule(siblings, start_time):
        if row["quest"].id == quest.id:
            return row["start"]
    return quest.start_time


def workout_end_datetime(quest):
    """Aware end instant, using the overnight wrap from scheduling.py."""

    siblings = Quest.objects.filter(
        user=quest.user,
        scheduled_date=quest.scheduled_date,
        category=quest.category,
    )
    start_time = _day_start_time(quest.user, quest.scheduled_date)
    for row in compute_schedule(siblings, start_time):
        if row["quest"].id == quest.id:
            return quest_end_datetime(
                quest.scheduled_date, row["start"], row["end"]
            )
    return quest_end_datetime(
        quest.scheduled_date, quest.start_time, quest.start_time
    )


def briefing_workout_facts(user, today=None):
    """Today's lead workout, or the no-training prompt."""

    today = today or timezone.localdate()
    quest = today_workout_quests(user, today).first()
    streak = workout_streak_for(user, today)
    rest_day = is_rest_day(user, today)
    if quest is None:
        return {
            "present": False,
            "rest_day": rest_day,
            "prompt": REST_DAY_BRIEFING if rest_day else NO_TRAINING_PROMPT,
            "title": "",
            "time_label": "",
            "exercise_count": 0,
            "streak": streak,
        }
    start = workout_start_time(quest)
    count = quest.workout_exercises.count()
    return {
        "present": True,
        "rest_day": rest_day,
        "prompt": "",
        "title": quest.title,
        "time_label": start.strftime("%H:%M"),
        "exercise_count": count,
        "streak": streak,
        "quest_id": quest.id,
    }


def workout_chat_facts(user, today=None):
    """Short workout lines for Mitoshi's signed-in chat context."""

    today = today or timezone.localdate()
    facts = briefing_workout_facts(user, today)
    streak = facts["streak"]
    recent = workouts_in_last_days(user, 7, today)
    if facts["present"]:
        count = facts["exercise_count"]
        noun = "exercise" if count == 1 else "exercises"
        today_line = (
            f"Today's workout: {facts['title']} at {facts['time_label']}, "
            f"{count} {noun}."
        )
    elif facts.get("rest_day"):
        today_line = f"Today's workout: {REST_DAY_PROMPT}."
    else:
        today_line = f"Today's workout: {NO_TRAINING_PROMPT}."
    day_word = "day" if streak == 1 else "days"
    return (
        f"{today_line} Workout streak: {streak} {day_word}. "
        f"Workouts in the last 7 days: {recent}."
    )


def _positive_int(raw, fallback):
    """Parse a POST integer, falling back when the value is missing or bad."""

    try:
        value = int(raw)
    except (TypeError, ValueError):
        return fallback
    if value < 1:
        return fallback
    return value


def sync_quest_exercises(quest, post_data):
    """Replace a workout quest's exercise rows from the add/edit form.

    Non-workout quests drop any leftover links. Selected exercises
    keep posted sets/reps/seconds, or the library defaults.
    """

    if not quest.is_workout:
        quest.workout_exercises.all().delete()
        return []

    selected_ids = []
    for raw in post_data.getlist("exercise_ids"):
        try:
            selected_ids.append(int(raw))
        except (TypeError, ValueError):
            continue

    exercises = {
        exercise.id: exercise
        for exercise in Exercise.objects.filter(id__in=selected_ids)
    }
    kept = []
    order = 0
    for exercise_id in selected_ids:
        exercise = exercises.get(exercise_id)
        if exercise is None:
            continue
        sets = _positive_int(
            post_data.get(f"sets_{exercise_id}"),
            exercise.default_sets,
        )
        reps = exercise.default_reps
        seconds = exercise.default_seconds
        if exercise.default_seconds:
            seconds = _positive_int(
                post_data.get(f"seconds_{exercise_id}"),
                exercise.default_seconds,
            )
            reps = None
        else:
            reps = _positive_int(
                post_data.get(f"reps_{exercise_id}"),
                exercise.default_reps or 1,
            )
            seconds = None
        link, _created = QuestExercise.objects.update_or_create(
            quest=quest,
            exercise=exercise,
            defaults={
                "order": order,
                "sets": sets,
                "reps": reps,
                "seconds": seconds,
            },
        )
        kept.append(link)
        order += 1

    quest.workout_exercises.exclude(
        id__in=[link.id for link in kept]
    ).delete()
    return kept


def create_mobility_session(user, today=None):
    """Create today's rest-day Mobility flow workout quest.

    If a Mobility flow workout already exists today, return it
    instead of stacking duplicates.
    """

    today = today or timezone.localdate()
    existing = Quest.objects.filter(
        user=user,
        scheduled_date=today,
        is_workout=True,
        title=MOBILITY_QUEST_TITLE,
    ).first()
    if existing is not None:
        return existing

    exercise = Exercise.objects.filter(slug=MOBILITY_SLUG).first()
    last = (
        Quest.objects.filter(user=user, scheduled_date=today)
        .order_by("-order")
        .first()
    )
    start = timezone.localtime().time().replace(second=0, microsecond=0)
    quest = Quest.objects.create(
        user=user,
        title=MOBILITY_QUEST_TITLE,
        category=Quest.ESSENTIAL,
        scheduled_date=today,
        duration_minutes=10,
        start_time=start,
        order=(last.order + 1) if last else 0,
        is_workout=True,
    )
    if exercise is not None:
        QuestExercise.objects.create(
            quest=quest,
            exercise=exercise,
            order=0,
            sets=exercise.default_sets,
            reps=exercise.default_reps,
            seconds=exercise.default_seconds,
        )
    return quest


def apply_missed_workout_penalties(user, today=None, now=None):
    """Open the Penalty Zone when a past workout is still incomplete.

    Uses the existing restriction helper. Overnight workouts whose
    real end is still ahead are left alone, matching the midnight
    overdue fix. Each missed quest is marked so a reload cannot
    escalate the Penalty Zone again. An empty rest day with no
    workout quest is free. A workout the hunter chose to schedule
    on a rest day still opens the full Penalty Zone if unfinished.
    """

    today = today or timezone.localdate()
    now = now or timezone.localtime()
    missed = list(
        Quest.objects.filter(
            user=user,
            is_workout=True,
            is_completed=False,
            scheduled_date__lt=today,
            workout_penalty_applied=False,
        ).order_by("scheduled_date", "id")
    )
    due = []
    for quest in missed:
        end_at = workout_end_datetime(quest)
        if now > end_at:
            from .toughness import skip_missed_workout_penalty

            # Pain, numbness, or tingling means stop. Flagged leftovers
            # never open the Penalty Zone.
            if skip_missed_workout_penalty(quest):
                continue
            due.append(quest)
    if not due:
        return None

    from sensei.services import activate_restriction

    titles = ", ".join(quest.title for quest in due[:3])
    # Mark first so a nested restriction lookup cannot apply twice.
    Quest.objects.filter(id__in=[quest.id for quest in due]).update(
        workout_penalty_applied=True
    )
    return activate_restriction(
        user,
        reason=f"Workout quest left incomplete: {titles}",
    )
