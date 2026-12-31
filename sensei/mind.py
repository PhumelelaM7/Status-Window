"""Deterministic Mind Training services.

Django chooses today's drill, validates the recall score, stores
one completion per hunter per day, and awards a small amount of
points and XP. Mitoshi may coach; this module writes the rows.
"""

from django.db import IntegrityError, transaction
from django.utils import timezone

from quests.models import Quest

from .drills import DRILL_ORDER, daily_session, get_drill
from .models import MindTrainingCompletion
from .services import SenseiValidationError, award_progress, rank_progress_frozen
from .unlocks import FEATURE_MIND_TRAINING, feature_unlocked


MIND_TRAINING_POINTS = 5
MIND_TRAINING_XP = 5


def drill_index_for(user, day):
    """Rotate through the library by date and hunter id."""

    return (int(user.id) + day.toordinal()) % len(DRILL_ORDER)


def todays_drill_key(user, day=None):
    """Return today's drill key for this hunter."""

    day = day or timezone.localdate()
    return DRILL_ORDER[drill_index_for(user, day)]


def todays_session(user, day=None):
    """Return today's drill with steps, prompts, and self-check."""

    day = day or timezone.localdate()
    drill = get_drill(todays_drill_key(user, day))
    return daily_session(drill, user, day)


def completion_for(user, day=None):
    """Return today's completion row, if the hunter already trained."""

    day = day or timezone.localdate()
    return MindTrainingCompletion.objects.filter(user=user, date=day).first()


def parse_recall_score(raw, score_max):
    """Accept an integer or an 'n/max' score inside 0..score_max."""

    text = str(raw if raw is not None else "").strip()
    if not text:
        raise SenseiValidationError("Enter your recall score.")

    if "/" in text:
        left, right = text.split("/", 1)
        try:
            score = int(left.strip())
            given_max = int(right.strip())
        except (TypeError, ValueError) as exc:
            raise SenseiValidationError("Score must look like 4/5 or a whole number.") from exc
        if given_max != int(score_max):
            raise SenseiValidationError(f"Score must be out of {score_max}.")
    else:
        try:
            score = int(text)
        except (TypeError, ValueError) as exc:
            raise SenseiValidationError("Score must be a whole number.") from exc

    if score < 0 or score > int(score_max):
        raise SenseiValidationError(f"Score must be between 0 and {score_max}.")
    return score


def mind_training_context(user):
    """Template context for the Sensei Mind Training panel."""

    unlocked = feature_unlocked(user, FEATURE_MIND_TRAINING)
    session = todays_session(user) if unlocked else None
    completion = completion_for(user) if unlocked else None
    quest_title = ""
    quest_added = False
    if session:
        quest_title = optional_quest_title(session["title"])
        quest_added = Quest.objects.filter(
            user=user,
            scheduled_date=timezone.localdate(),
            title=quest_title,
            category=Quest.OPTIONAL,
        ).exists()
    return {
        "mind_training_unlocked": unlocked,
        "mind_training": session,
        "mind_training_done": completion,
        "mind_training_quest_title": quest_title,
        "mind_training_quest_added": quest_added,
        "mind_training_points": MIND_TRAINING_POINTS,
        "mind_training_xp": MIND_TRAINING_XP,
    }


def optional_quest_title(drill_title):
    """Today-board title for the optional Mind Training quest."""

    return f"Mind training: {drill_title}"


@transaction.atomic
def complete_mind_training(user, score_raw, drill_key=None):
    """Mark today's drill done, store the score, and award once.

    A second submit on the same date is rejected. Penalty Zone
    rank_progress locks still freeze XP through award_progress.
    """

    if not feature_unlocked(user, FEATURE_MIND_TRAINING):
        raise SenseiValidationError("Mind Training is locked.")

    day = timezone.localdate()
    session = todays_session(user, day)
    posted_key = (drill_key or session["key"]).strip()
    if posted_key != session["key"]:
        raise SenseiValidationError("Complete today's drill, hunter.")

    if completion_for(user, day):
        raise SenseiValidationError("Mind Training is already complete today.")

    score = parse_recall_score(score_raw, session["score_max"])
    frozen = rank_progress_frozen(user)
    try:
        completion = MindTrainingCompletion.objects.create(
            user=user,
            drill_key=session["key"],
            date=day,
            score=score,
            score_max=session["score_max"],
            points_awarded=MIND_TRAINING_POINTS,
            xp_awarded=0 if frozen else MIND_TRAINING_XP,
        )
    except IntegrityError as exc:
        raise SenseiValidationError("Mind Training is already complete today.") from exc

    award_progress(user, points=MIND_TRAINING_POINTS, xp=MIND_TRAINING_XP)
    return completion


@transaction.atomic
def add_mind_training_quest(user):
    """Add today's drill as an optional daily quest, once."""

    if not feature_unlocked(user, FEATURE_MIND_TRAINING):
        raise SenseiValidationError("Mind Training is locked.")

    day = timezone.localdate()
    session = todays_session(user, day)
    title = optional_quest_title(session["title"])
    existing = Quest.objects.filter(
        user=user,
        scheduled_date=day,
        title=title,
    ).first()
    if existing:
        return existing, False

    last = (
        Quest.objects.filter(user=user, scheduled_date=day)
        .order_by("-order")
        .first()
    )
    quest = Quest.objects.create(
        user=user,
        title=title,
        scheduled_date=day,
        duration_minutes=session["duration_minutes"],
        category=Quest.OPTIONAL,
        order=(last.order + 1) if last else 0,
    )
    return quest, True
