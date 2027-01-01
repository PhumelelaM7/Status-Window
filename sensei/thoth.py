"""Audience with Thoth after a hunter completes a goal.

Thoth is Mitoshi's master. Django grants the decree. Groq may
write the verdict once; the cached text is reused on every reload.
"""

import json

from django.db import IntegrityError, transaction
from django.utils import timezone

from quests.models import Quest

from .client import complete_thoth
from .models import GoalJudgment, ThothAudience
from .persona import THOTH_PERSONA_VERSION, build_thoth_messages
from .services import (
    award_progress,
    clear_restriction,
    get_active_restriction,
    rank_progress_frozen,
)


THOTH_TITLES = (
    "Scribe of Discipline",
    "Keeper of the Dawn Watch",
    "Bearer of the Feather",
    "Seeker of Ma'at",
    "Warden of the Reed",
    "Guardian of the Scale",
    "Herald of the Ibis Gate",
    "Keeper of the Night Record",
)

THOTH_XP_BASE = 100
THOTH_XP_PER_QUEST = 10
THOTH_XP_CAP = 300

MITOSHI_HANDOFF = "Your goal is complete. My master will see you now."


def pending_audience(user):
    """Oldest unseen audience for this hunter, or None."""

    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return (
        ThothAudience.objects.filter(user=user, seen=False)
        .order_by("created_at", "id")
        .first()
    )


def latest_audience(user):
    """Most recent audience, seen or not."""

    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return (
        ThothAudience.objects.filter(user=user)
        .order_by("-created_at", "-id")
        .first()
    )


def latest_title(user):
    """Latest title Thoth granted, or empty string."""

    audience = latest_audience(user)
    if audience is None:
        return ""
    return audience.title_granted


def hall_unlocked(user):
    """Hall of Thoth opens after the first audience."""

    if user is None or not getattr(user, "is_authenticated", False):
        return False
    return ThothAudience.objects.filter(user=user).exists()


def thoth_status_line(user):
    """Short context so Mitoshi's next counsel can name the audience."""

    audience = latest_audience(user)
    if audience is None:
        return (
            "Thoth is your master. He judges completed goals, grants titles, "
            "and alone may lift the Penalty Zone early."
        )
    seen = "accepted" if audience.seen else "awaiting acceptance"
    return (
        f"Latest audience with Thoth ({seen}): goal '{audience.goal_title}', "
        f"title '{audience.title_granted}', {audience.xp_line()}, "
        f"{audience.rank_line()}. Verdict: {audience.verdict}"
    )


def collect_goal_stats(user, goal):
    """Real quest, judgment, rank, and Penalty Zone facts for the verdict."""

    today = timezone.localdate()
    created = timezone.localtime(goal.created_at).date()
    days_taken = max(0, (today - created).days)

    linked = Quest.objects.filter(user=user, goal=goal)
    if linked.exists():
        quests_kept = linked.filter(is_completed=True).count()
        quests_missed = linked.filter(is_completed=False).count()
        workouts_kept = linked.filter(is_workout=True, is_completed=True).count()
        workouts_missed = linked.filter(is_workout=True, is_completed=False).count()
        quest_scope = "linked"
        judgment_qs = GoalJudgment.objects.filter(user=user).filter(
            models_q_goal_or_linked(goal, linked)
        )
    else:
        period = Quest.objects.filter(
            user=user,
            scheduled_date__gte=created,
            scheduled_date__lte=today,
        )
        quests_kept = period.filter(is_completed=True).count()
        quests_missed = period.filter(is_completed=False).count()
        workouts_kept = period.filter(is_workout=True, is_completed=True).count()
        workouts_missed = period.filter(is_workout=True, is_completed=False).count()
        quest_scope = "period"
        judgment_qs = GoalJudgment.objects.filter(
            user=user,
            created_at__date__gte=created,
            created_at__date__lte=today,
        )

    profile = user.profile
    profile.refresh_from_db()
    restriction = get_active_restriction(user)
    return {
        "goal_title": goal.title,
        "days_taken": days_taken,
        "quests_kept": quests_kept,
        "quests_missed": quests_missed,
        "workouts_kept": workouts_kept,
        "workouts_missed": workouts_missed,
        "quest_scope": quest_scope,
        "judgments_pass": judgment_qs.filter(
            verdict=GoalJudgment.VERDICT_PASS
        ).count(),
        "judgments_partial": judgment_qs.filter(
            verdict=GoalJudgment.VERDICT_PARTIAL
        ).count(),
        "judgments_fail": judgment_qs.filter(
            verdict=GoalJudgment.VERDICT_FAIL
        ).count(),
        "rank": profile.rank,
        "level": profile.level,
        "xp": profile.xp,
        "penalty_zone_active": restriction is not None,
        "penalty_tier": restriction.penalty_tier if restriction else 0,
        "rank_progress_frozen": rank_progress_frozen(user),
    }


def models_q_goal_or_linked(goal, linked):
    """Judgments tied to this goal or to quests linked to it."""

    from django.db.models import Q

    return Q(goal=goal) | Q(quest_id__in=linked.values_list("id", flat=True))


def choose_title(user, stats):
    """Pick a curated title from audience count and goal stats."""

    prior = ThothAudience.objects.filter(user=user).count()
    index = (
        prior
        + int(stats.get("quests_kept") or 0)
        + int(stats.get("days_taken") or 0)
        + int(stats.get("judgments_pass") or 0)
    ) % len(THOTH_TITLES)
    return THOTH_TITLES[index]


def thoth_xp_for(quests_kept):
    """Modest bonus XP: 100 plus 10 per kept quest, cap 300."""

    kept = max(0, int(quests_kept or 0))
    return min(THOTH_XP_CAP, THOTH_XP_BASE + (THOTH_XP_PER_QUEST * kept))


def fallback_verdict(stats):
    """Deterministic Thoth verdict when Groq cannot answer."""

    days = int(stats.get("days_taken") or 0)
    kept = int(stats.get("quests_kept") or 0)
    missed = int(stats.get("quests_missed") or 0)
    workouts_kept = int(stats.get("workouts_kept") or 0)
    workouts_missed = int(stats.get("workouts_missed") or 0)
    title = (stats.get("goal_title") or "this goal").strip()
    if days <= 0:
        opening = "I have weighed this day."
    elif days == 1:
        opening = "I have weighed 1 day."
    else:
        opening = f"I have weighed {days} days."
    kept_word = "quest" if kept == 1 else "quests"
    missed_word = "quest" if missed == 1 else "quests"
    return (
        f"{opening} {kept} {kept_word} kept, {missed} {missed_word} broken, "
        f"{workouts_kept} workouts kept, {workouts_missed} workouts missed, "
        f"for {title}. The record is written. Rise, hunter."
    )


def parse_thoth_verdict(raw, stats):
    """Accept a short verdict string. Invalid Groq text uses the fallback."""

    fallback = fallback_verdict(stats)
    payload = None
    text = ""
    if isinstance(raw, dict):
        payload = raw
    else:
        blob = (raw or "").strip()
        if blob.startswith("```"):
            blob = blob.strip("`")
            if blob.lower().startswith("json"):
                blob = blob[4:]
            blob = blob.strip()
        try:
            payload = json.loads(blob)
        except (TypeError, json.JSONDecodeError):
            payload = None
            if blob and not blob.startswith("{"):
                text = blob
    if isinstance(payload, dict):
        text = str(payload.get("verdict") or payload.get("reply") or "").strip()
    text = " ".join(text.split())
    lowered = text.lower()
    banned = ("groq", "llama", "openai", "as an ai", "language model", "i am an ai")
    if not text or any(marker in lowered for marker in banned):
        return fallback
    return text[:600]


def request_verdict(stats, user=None):
    """One Groq call, or the deterministic fallback."""

    messages = build_thoth_messages(stats)
    raw = complete_thoth(
        messages,
        fallback_text=fallback_verdict(stats),
        user=user,
    )
    return parse_thoth_verdict(raw, stats)


def existing_audience_for_goal(goal):
    """Return the audience already stored for this goal, if any."""

    if goal is None or not goal.pk:
        return None
    return ThothAudience.objects.filter(goal=goal).first()


def grant_audience(user, goal):
    """Create one audience for this goal completion, or return the existing row.

    Rewards apply only when the row is first created. A later toggle
    of the same goal reuses the cached verdict and decree.
    """

    existing = existing_audience_for_goal(goal)
    if existing is not None:
        return existing, False

    stats = collect_goal_stats(user, goal)
    verdict = request_verdict(stats, user=user)
    title = choose_title(user, stats)
    bonus_xp = thoth_xp_for(stats["quests_kept"])

    try:
        with transaction.atomic():
            locked_goal = type(goal).objects.select_for_update().get(pk=goal.pk)
            existing = existing_audience_for_goal(locked_goal)
            if existing is not None:
                return existing, False

            profile = user.profile
            profile.refresh_from_db()
            rank_before = profile.rank
            audience = ThothAudience.objects.create(
                user=user,
                goal=locked_goal,
                goal_title=locked_goal.title[:200],
                verdict=verdict,
                title_granted=title,
                xp_awarded=0,
                rank_before=rank_before,
                rank_after=rank_before,
                penalty_lifted=False,
                seen=False,
                persona_version=THOTH_PERSONA_VERSION,
                quests_kept=stats["quests_kept"],
                quests_missed=stats["quests_missed"],
                days_taken=stats["days_taken"],
            )

            frozen = rank_progress_frozen(user)
            penalty_lifted = False
            xp_awarded = 0
            if frozen:
                restriction = get_active_restriction(user)
                if restriction is not None:
                    clear_restriction(
                        restriction,
                        note="Thoth lifted the Penalty Zone.",
                    )
                    penalty_lifted = True
            else:
                award_progress(user, points=0, xp=bonus_xp)
                xp_awarded = bonus_xp

            profile.refresh_from_db()
            audience.xp_awarded = xp_awarded
            audience.rank_after = profile.rank
            audience.penalty_lifted = penalty_lifted
            audience.save(
                update_fields=["xp_awarded", "rank_after", "penalty_lifted"]
            )
            return audience, True
    except IntegrityError:
        existing = existing_audience_for_goal(goal)
        if existing is not None:
            return existing, False
        raise


def mark_audience_seen(audience):
    """Record that the hunter accepted the decree."""

    if not audience.seen:
        audience.seen = True
        audience.save(update_fields=["seen"])
    return audience
