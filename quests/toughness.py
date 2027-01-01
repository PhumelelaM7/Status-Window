"""Optional workout toughness: One More, pain flags, and Hard Thing First.

Extra work is always opt-in. Pain, numbness, or tingling means stop.
Rest days stay free. None of these paths open the Penalty Zone.
"""

from datetime import time, timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import Exercise, HardThingFirstAward, OneMoreSet, Quest, QuestExercise
from .workouts import is_rest_day


ONE_MORE_XP = 10
HARD_THING_FIRST_XP = 5
NOON = time(12, 0)

ONE_MORE_PROMPT = 'The first "done" is a lie your mind tells. One more set?'
ONE_MORE_TITLE = "[ ONE MORE ]"
PAIN_SKIP_LINE = (
    "Pain, numbness, or tingling means stop. Skip the flagged movement. "
    "No penalty."
)
HARD_THING_HINT = "Hard thing first. Finish this workout before noon for +5 XP."
HARD_THING_LABEL = "Hard thing first"

# Mobility and cardio-walk work stay out of the extra-set offer.
EXCLUDED_ONE_MORE_CATEGORIES = {Exercise.MOBILITY, Exercise.CARDIO}


def local_now(now=None):
    """Aware local datetime, defaulting to Django's current local time."""

    if now is None:
        return timezone.localtime()
    if timezone.is_naive(now):
        return timezone.make_aware(now, timezone.get_current_timezone())
    return timezone.localtime(now)


def is_cardio_walk(exercise):
    """True for cardio-category moves and any walk-named exercise."""

    if exercise is None:
        return False
    if exercise.category == Exercise.CARDIO:
        return True
    blob = f"{exercise.slug} {exercise.name}".lower()
    return "walk" in blob


def excluded_from_one_more(item):
    """True when this row cannot receive an extra One More set."""

    exercise = item.exercise
    if item.pain_flagged:
        return True
    if exercise.category in EXCLUDED_ONE_MORE_CATEGORIES:
        return True
    return is_cardio_walk(exercise)


def pain_flagged_today(user, day=None):
    """True when any exercise on this local day carries a pain flag."""

    day = day or timezone.localdate()
    return QuestExercise.objects.filter(
        quest__user=user,
        quest__scheduled_date=day,
        quest__is_workout=True,
        pain_flagged=True,
    ).exists()


def eligible_one_more_items(quest):
    """Exercise rows that may take the optional extra set."""

    rows = []
    for item in quest.workout_items():
        if excluded_from_one_more(item):
            continue
        rows.append(item)
    return rows


def one_more_offer_open(quest, user=None, today=None):
    """True when the quest detail should show the One More card."""

    user = user or quest.user
    today = today or timezone.localdate()
    if not quest.is_workout:
        return False
    if quest.one_more_declined:
        return False
    if OneMoreSet.objects.filter(quest=quest).exists():
        return False
    if not quest.workout_ready_to_complete():
        return False
    if is_rest_day(user, quest.scheduled_date):
        return False
    if pain_flagged_today(user, quest.scheduled_date):
        return False
    return bool(eligible_one_more_items(quest))


def quest_detail_context(quest, now=None):
    """Template flags for pain, One More, and the morning bonus hint."""

    now = local_now(now)
    today = now.date()
    items = list(quest.workout_items()) if quest.is_workout else []
    pain_items = [item for item in items if item.pain_flagged]
    one_more = None
    if quest.is_workout:
        one_more = OneMoreSet.objects.filter(quest=quest).select_related(
            "quest_exercise__exercise"
        ).first()
    show_hard_thing = (
        quest.is_workout
        and not quest.is_completed
        and not quest.is_failed
        and quest.scheduled_date == today
        and now.time() < NOON
        and not HardThingFirstAward.objects.filter(user=quest.user, date=today).exists()
    )
    return {
        "pain_skip_line": PAIN_SKIP_LINE if pain_items else "",
        "show_one_more": one_more_offer_open(quest, quest.user, quest.scheduled_date),
        "one_more_title": ONE_MORE_TITLE,
        "one_more_prompt": ONE_MORE_PROMPT,
        "one_more_choices": eligible_one_more_items(quest) if quest.is_workout else [],
        "one_more": one_more,
        "show_hard_thing_hint": show_hard_thing,
        "hard_thing_hint": HARD_THING_HINT,
    }


def toggle_pain_flag(item):
    """Flip the pain flag on one exercise row. Never applies a penalty."""

    item.pain_flagged = not item.pain_flagged
    item.save(update_fields=["pain_flagged"])
    return item.pain_flagged


def decline_one_more(quest):
    """Close the One More card. Declining has no XP or penalty effect."""

    if not quest.one_more_declined:
        quest.one_more_declined = True
        quest.save(update_fields=["one_more_declined"])
    return quest


def accept_one_more(quest, item_id):
    """Add one extra set to a chosen eligible exercise.

    Returns the OneMoreSet row, or None when the offer is closed
    or the chosen row is excluded.
    """

    if not one_more_offer_open(quest):
        return None
    try:
        item_id = int(item_id)
    except (TypeError, ValueError):
        return None
    item = next(
        (row for row in eligible_one_more_items(quest) if row.id == item_id),
        None,
    )
    if item is None:
        return None
    with transaction.atomic():
        item.sets = int(item.sets or 0) + 1
        item.save(update_fields=["sets"])
        row = OneMoreSet.objects.create(
            user=quest.user,
            quest=quest,
            quest_exercise=item,
        )
    return row


def mark_one_more_done(quest, user):
    """Mark the extra set done and award +10 XP once per workout quest."""

    row = OneMoreSet.objects.filter(quest=quest, user=user).first()
    if row is None:
        return None
    if row.is_done and row.xp_awarded:
        return row
    from sensei.services import award_progress, rank_progress_frozen

    with transaction.atomic():
        locked = OneMoreSet.objects.select_for_update().get(pk=row.pk)
        if locked.is_done and locked.xp_awarded:
            return locked
        locked.is_done = True
        awarded = 0
        if not locked.xp_awarded:
            award_progress(user, xp=ONE_MORE_XP)
            if not rank_progress_frozen(user):
                awarded = ONE_MORE_XP
            locked.xp_awarded = awarded or ONE_MORE_XP
        locked.save(update_fields=["is_done", "xp_awarded"])
    return locked


def maybe_award_hard_thing_first(quest, user, now=None):
    """Award +5 XP when a workout finishes before 12:00 on its day.

    The boundary is exclusive: 11:59 local time awards, 12:00 does
    not. One award per hunter per local day. Rest-day workouts
    still qualify if they finish before noon; rest itself stays free.
    """

    if not quest.is_workout:
        return None
    now = local_now(now)
    today = now.date()
    if quest.scheduled_date != today:
        return None
    if now.time() >= NOON:
        return None
    if HardThingFirstAward.objects.filter(user=user, date=today).exists():
        return None

    from sensei.services import award_progress, rank_progress_frozen

    try:
        with transaction.atomic():
            award = HardThingFirstAward.objects.create(
                user=user,
                date=today,
                quest=quest,
                xp_awarded=0,
            )
            award_progress(user, xp=HARD_THING_FIRST_XP)
            awarded = 0 if rank_progress_frozen(user) else HARD_THING_FIRST_XP
            award.xp_awarded = awarded or HARD_THING_FIRST_XP
            award.save(update_fields=["xp_awarded"])
            return award
    except IntegrityError:
        return HardThingFirstAward.objects.filter(user=user, date=today).first()


def reverse_hard_thing_first(quest, user):
    """Take back the morning bonus if this quest's completion is undone."""

    award = HardThingFirstAward.objects.filter(
        user=user,
        quest=quest,
        date=quest.scheduled_date,
    ).first()
    if award is None:
        return None
    from sensei.services import award_progress

    xp = award.xp_awarded or HARD_THING_FIRST_XP
    award.delete()
    if xp:
        award_progress(user, xp=-xp)
    return award


def workout_blocked_only_by_pain(quest):
    """True when every unfinished exercise on this workout is pain-flagged."""

    if not quest.is_workout:
        return False
    unfinished = quest.workout_exercises.filter(is_done=False)
    if not unfinished.exists():
        return False
    return not unfinished.filter(pain_flagged=False).exists()


def skip_missed_workout_penalty(quest):
    """Pain-flagged leftovers never open the Penalty Zone."""

    return workout_blocked_only_by_pain(quest)
