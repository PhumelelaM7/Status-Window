"""Deterministic Sensei services.

Mitoshi may propose JSON. These functions validate that payload
and are the only path that mutates Profile, Quest, Goal, or
RestrictionState rows.
"""

import json
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from accounts.models import Profile
from goals.models import Goal
from quests.models import Quest

from .client import complete, daily_turn_limit, fallback_payload, turns_remaining
from .models import GoalJudgment, RestrictionState, SenseiMessage
from .persona import build_chat_messages
from .unlocks import (
    append_next_step_guidance,
    evaluate_unlocks,
    next_step_hint,
)


ALLOWED_ACTION_TYPES = {"create_quest", "create_goal"}
ALLOWED_VERDICTS = {
    GoalJudgment.VERDICT_PASS,
    GoalJudgment.VERDICT_PARTIAL,
    GoalJudgment.VERDICT_FAIL,
}

# Rewards applied by Django, never taken from the model.
JUDGMENT_REWARDS = {
    GoalJudgment.VERDICT_PASS: {"points": 20, "xp": 25},
    GoalJudgment.VERDICT_PARTIAL: {"points": 10, "xp": 10},
    GoalJudgment.VERDICT_FAIL: {"points": 0, "xp": 0},
}

QUEST_COMPLETE_XP = 10
GOAL_COMPLETE_XP = 50

RECOVERY_TITLES = {
    1: "Recovery Quest: 20-minute focused reset",
    2: "Recovery Quest: finish one Essential quest with proof",
    3: "Recovery Quest: clear today's Essential board",
}

class SenseiValidationError(ValueError):
    """Raised when model output or a confirmed action is not safe to apply."""


def rank_progress_frozen(user):
    """True when an active Penalty Zone lock freezes XP/level/rank."""

    restriction = get_active_restriction(user)
    return bool(
        restriction and restriction.locks(RestrictionState.FEATURE_RANK_PROGRESS)
    )


def focus_perks_locked(user):
    """True when an active Penalty Zone lock hides focus-mode perks."""

    restriction = get_active_restriction(user)
    return bool(
        restriction and restriction.locks(RestrictionState.FEATURE_FOCUS_PERKS)
    )


def award_progress(user, points=0, xp=0):
    """Award points and, unless rank_progress is frozen, XP/level/rank.

    Points still move during a Penalty Zone so ordinary quest
    completion keeps working. Rank, level, and XP stay frozen
    until the restriction clears.
    """

    profile = user.profile
    if points:
        profile.adjust_points(points)
        profile.refresh_from_db()
    if xp:
        profile.award_xp(xp, frozen=rank_progress_frozen(user))
        profile.refresh_from_db()
    return profile


# Guards against activate_restriction -> get_active_restriction recursion
# while a missed workout is opening the Penalty Zone.
_APPLYING_MISSED_WORKOUTS = set()


def get_active_restriction(user):
    """Return the user's active restriction, auto-clearing expiry first."""

    expire_restrictions(user)
    user_id = getattr(user, "pk", None)
    if user_id is not None and user_id not in _APPLYING_MISSED_WORKOUTS:
        _APPLYING_MISSED_WORKOUTS.add(user_id)
        try:
            # Missed workout quests reuse this same Penalty Zone path.
            from quests.workouts import apply_missed_workout_penalties

            apply_missed_workout_penalties(user)
        finally:
            _APPLYING_MISSED_WORKOUTS.discard(user_id)
    return (
        RestrictionState.objects.filter(user=user, is_active=True)
        .order_by("-created_at", "-id")
        .first()
    )


def expire_restrictions(user=None):
    """Clear active restrictions whose expires_at has passed.

    Users always have this time-based exit in addition to the
    Recovery Quest.
    """

    now = timezone.now()
    qs = RestrictionState.objects.filter(is_active=True, expires_at__isnull=False)
    if user is not None:
        qs = qs.filter(user=user)
    cleared = 0
    for restriction in qs:
        if restriction.is_expired(now):
            clear_restriction(restriction, note="Restriction expired.")
            cleared += 1
    return cleared


def clear_restriction(restriction, note=""):
    """Deactivate a restriction and stamp cleared_at."""

    restriction.is_active = False
    restriction.cleared_at = timezone.now()
    if note and not restriction.recovery_quest_completed:
        restriction.reason = (restriction.reason + " " + note).strip()
    restriction.save(
        update_fields=["is_active", "cleared_at", "reason", "recovery_quest_completed"]
    )
    return restriction


def locked_features_for_tier(tier):
    """Feature locks for a Penalty Zone tier. Rank freeze starts at tier 1."""

    features = [RestrictionState.FEATURE_RANK_PROGRESS]
    if tier >= 2:
        features.append(RestrictionState.FEATURE_FOCUS_PERKS)
    return features


def activate_restriction(user, reason, tier=None):
    """Open or escalate the Penalty Zone and assign a Recovery Quest."""

    current = get_active_restriction(user)
    if current:
        next_tier = min(RestrictionState.TIER_MAX, current.penalty_tier + 1)
        current.is_active = False
        current.cleared_at = timezone.now()
        current.save(update_fields=["is_active", "cleared_at"])
    else:
        next_tier = 1
    if tier is not None:
        next_tier = max(1, min(RestrictionState.TIER_MAX, int(tier)))

    hours = 24 * next_tier
    return RestrictionState.objects.create(
        user=user,
        is_active=True,
        penalty_tier=next_tier,
        locked_features=locked_features_for_tier(next_tier),
        reason=reason or "Judgment failed.",
        expires_at=timezone.now() + timedelta(hours=hours),
        recovery_quest_title=RECOVERY_TITLES[next_tier],
        recovery_quest_completed=False,
    )


def complete_recovery_quest(user, proof_text=""):
    """Clear the active restriction after the Recovery Quest is done."""

    restriction = get_active_restriction(user)
    if restriction is None:
        raise SenseiValidationError("No active Penalty Zone restriction.")
    restriction.recovery_quest_completed = True
    restriction.save(update_fields=["recovery_quest_completed"])
    clear_restriction(restriction, note="Recovery Quest completed.")
    if proof_text:
        SenseiMessage.objects.create(
            user=user,
            role=SenseiMessage.ROLE_SYSTEM,
            content=f"Recovery Quest cleared: {proof_text.strip()[:500]}",
        )
    return restriction


def parse_sensei_json(raw):
    """Parse and validate Mitoshi's JSON payload.

    Invalid JSON becomes a fallback-shaped error at the caller;
    this function raises SenseiValidationError so views never
    write from untrusted text.
    """

    if isinstance(raw, dict):
        data = raw
    else:
        text = (raw or "").strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.lower().startswith("json"):
                text = text[4:]
            text = text.strip()
        try:
            data = json.loads(text)
        except (TypeError, json.JSONDecodeError) as exc:
            raise SenseiValidationError("Sensei reply was not valid JSON.") from exc

    if not isinstance(data, dict):
        raise SenseiValidationError("Sensei reply must be a JSON object.")

    reply = str(data.get("reply") or "").strip()
    if not reply:
        raise SenseiValidationError("Sensei reply text is required.")

    verdict = data.get("judgment_verdict", None)
    if verdict in ("", "null"):
        verdict = None
    if verdict is not None and verdict not in ALLOWED_VERDICTS:
        raise SenseiValidationError("judgment_verdict must be pass, partial, fail, or null.")

    try:
        confidence = float(data.get("confidence", 0) or 0)
    except (TypeError, ValueError) as exc:
        raise SenseiValidationError("confidence must be a number.") from exc
    confidence = max(0.0, min(1.0, confidence))

    reason = str(data.get("reason") or "").strip()
    actions = data.get("proposed_actions") or []
    if not isinstance(actions, list):
        raise SenseiValidationError("proposed_actions must be a list.")

    cleaned_actions = []
    for action in actions:
        cleaned_actions.append(validate_proposed_action(action))

    return {
        "reply": reply[:4000],
        "proposed_actions": cleaned_actions,
        "judgment_verdict": verdict,
        "confidence": confidence,
        "reason": reason[:2000],
    }


def validate_proposed_action(action):
    """Accept only known action shapes. Unknown types are rejected."""

    if not isinstance(action, dict):
        raise SenseiValidationError("Each proposed action must be an object.")
    action_type = str(action.get("type") or "").strip()
    if action_type not in ALLOWED_ACTION_TYPES:
        raise SenseiValidationError(f"Unsupported action type: {action_type or 'missing'}.")

    if action_type == "create_quest":
        title = str(action.get("title") or "").strip()
        if not title:
            raise SenseiValidationError("create_quest needs a title.")
        try:
            duration = int(action.get("duration_minutes") or 30)
        except (TypeError, ValueError) as exc:
            raise SenseiValidationError("duration_minutes must be an integer.") from exc
        duration = max(5, min(duration, 240))
        category = str(action.get("category") or Quest.ESSENTIAL).strip().lower()
        if category not in {Quest.ESSENTIAL, Quest.FLEXIBLE, Quest.OPTIONAL}:
            category = Quest.ESSENTIAL
        return {
            "type": "create_quest",
            "title": title[:200],
            "duration_minutes": duration,
            "category": category,
        }

    title = str(action.get("title") or "").strip()
    why = str(action.get("why_it_matters") or "").strip()
    success = str(action.get("success_definition") or "").strip()
    if not title or not why or not success:
        raise SenseiValidationError(
            "create_goal needs title, why_it_matters, and success_definition."
        )
    term = str(action.get("term") or Goal.SHORT_TERM).strip().lower()
    if term not in {Goal.SHORT_TERM, Goal.LONG_TERM}:
        term = Goal.SHORT_TERM
    return {
        "type": "create_goal",
        "title": title[:200],
        "why_it_matters": why[:2000],
        "success_definition": success[:2000],
        "term": term,
    }


def apply_confirmed_action(user, action):
    """Execute one user-confirmed action through Django, never the LLM."""

    cleaned = validate_proposed_action(action)
    if cleaned["type"] == "create_quest":
        last = (
            Quest.objects.filter(user=user, scheduled_date=timezone.localdate())
            .order_by("-order")
            .first()
        )
        quest = Quest.objects.create(
            user=user,
            title=cleaned["title"],
            scheduled_date=timezone.localdate(),
            duration_minutes=cleaned["duration_minutes"],
            category=cleaned["category"],
            order=(last.order + 1) if last else 0,
        )
        evaluate_unlocks(user)
        return {"type": "create_quest", "id": quest.id, "title": quest.title}

    goal = Goal.objects.create(
        user=user,
        title=cleaned["title"],
        why_it_matters=cleaned["why_it_matters"],
        success_definition=cleaned["success_definition"],
        term=cleaned["term"],
    )
    evaluate_unlocks(user)
    return {"type": "create_goal", "id": goal.id, "title": goal.title}


def _history_messages(user):
    """Build the Groq message list from the persona, unlock step, and window."""

    profile = user.profile
    restriction = get_active_restriction(user)
    state = evaluate_unlocks(user)
    status_line = (
        f"Hunter {profile.display_name or user.username}: "
        f"points={profile.points} xp={profile.xp} level={profile.level} rank={profile.rank}."
    )
    if restriction:
        status_line += (
            f" PENALTY ZONE active tier {restriction.penalty_tier}. "
            f"Recovery Quest: {restriction.recovery_quest_title}."
        )
    from .thoth import thoth_status_line

    status_line += " " + thoth_status_line(user)
    history = []
    for row in SenseiMessage.sliding_window(user):
        if row.role in {SenseiMessage.ROLE_USER, SenseiMessage.ROLE_ASSISTANT}:
            history.append({"role": row.role, "content": row.content})
    from quests.workouts import workout_chat_facts

    status_line = f"{status_line} {workout_chat_facts(user)}"
    return build_chat_messages(
        "signed_in",
        history=history,
        unlock_step=state.step,
        next_action=next_step_hint(user),
        extra_status=status_line,
    )


def _safe_parse(raw, kind, user_text):
    """Parse model output, falling back to deterministic Mitoshi JSON."""

    try:
        return parse_sensei_json(raw)
    except SenseiValidationError:
        return parse_sensei_json(fallback_payload(kind=kind, user_text=user_text, reason="invalid-json"))


@transaction.atomic
def chat_with_sensei(user, user_text, confirm_action=None):
    """Store a user turn, ask Mitoshi, persist the reply, optionally apply an action.

    The daily cap is checked before the user message is stored so
    a capped request does not consume extra history. Mutations
    from confirm_action run only after validate_proposed_action.
    """

    SenseiMessage.purge_expired()
    text = (user_text or "").strip()
    applied = None

    if confirm_action:
        applied = apply_confirmed_action(user, confirm_action)

    if not text and applied:
        reply = append_next_step_guidance(
            user, "Confirmed. The System has recorded that action."
        )
        return {
            "reply": reply,
            "proposed_actions": [],
            "judgment_verdict": None,
            "confidence": 1.0,
            "reason": "User confirmed a proposed action.",
            "turns_remaining": turns_remaining(user),
            "applied_action": applied,
            "capped": False,
        }

    if not text:
        raise SenseiValidationError("Message text is required.")

    remaining_before = turns_remaining(user)
    if remaining_before <= 0:
        payload = parse_sensei_json(fallback_payload(kind="capped"))
        payload["reply"] = append_next_step_guidance(user, payload["reply"])
        payload["turns_remaining"] = 0
        payload["applied_action"] = applied
        payload["capped"] = True
        return payload

    history = _history_messages(user)
    raw = complete(
        user,
        history + [{"role": "user", "content": text}],
        user_text=text,
        kind="chat",
    )
    payload = _safe_parse(raw, kind="chat", user_text=text)
    # Chat must never smuggle a judgment verdict into a mutation.
    payload["judgment_verdict"] = None
    SenseiMessage.objects.create(
        user=user,
        role=SenseiMessage.ROLE_USER,
        content=text[:4000],
    )
    # Unlock from the stored user turn, never from the model reply.
    evaluate_unlocks(user)
    payload["reply"] = append_next_step_guidance(user, payload["reply"])
    SenseiMessage.objects.create(
        user=user,
        role=SenseiMessage.ROLE_ASSISTANT,
        content=payload["reply"],
    )
    payload["turns_remaining"] = turns_remaining(user)
    payload["applied_action"] = applied
    payload["capped"] = False
    return payload


def _owned_target(user, quest_id=None, goal_id=None):
    """Load a quest or goal that belongs to this user, or raise."""

    quest = None
    goal = None
    if quest_id:
        quest = Quest.objects.filter(id=quest_id, user=user).first()
        if quest is None:
            raise SenseiValidationError("Quest not found.")
    if goal_id:
        goal = Goal.objects.filter(id=goal_id, user=user).first()
        if goal is None:
            raise SenseiValidationError("Goal not found.")
    if quest is None and goal is None:
        raise SenseiValidationError("Submit a quest_id or goal_id to judge.")
    return quest, goal


@transaction.atomic
def judge_target(user, reflection_text, quest_id=None, goal_id=None):
    """Judge a quest or goal reflection and apply deterministic outcomes.

    pass/partial award fixed points and XP. fail opens the Penalty
    Zone with a Recovery Quest. The LLM cannot set points_delta.
    """

    SenseiMessage.purge_expired()
    reflection = (reflection_text or "").strip()
    if len(reflection) < 3:
        raise SenseiValidationError("Reflection text is required.")

    quest, goal = _owned_target(user, quest_id=quest_id, goal_id=goal_id)
    target_label = quest.title if quest else goal.title
    prompt = (
        f"Judge this hunter's proof for '{target_label}'. "
        f"Reflection: {reflection}"
    )
    raw = complete(
        user,
        _history_messages(user) + [{"role": "user", "content": prompt}],
        user_text=reflection,
        kind="judge",
    )
    payload = _safe_parse(raw, kind="judge", user_text=reflection)
    verdict = payload["judgment_verdict"]
    if verdict not in ALLOWED_VERDICTS:
        # A chat-shaped reply cannot skip judgment. Score locally.
        fallback = parse_sensei_json(
            fallback_payload(kind="judge", user_text=reflection, reason="missing-verdict")
        )
        verdict = fallback["judgment_verdict"]
        payload["confidence"] = fallback["confidence"]
        payload["reason"] = fallback["reason"]
        payload["reply"] = fallback["reply"]

    rewards = JUDGMENT_REWARDS[verdict]
    restriction = None
    if verdict in {GoalJudgment.VERDICT_PASS, GoalJudgment.VERDICT_PARTIAL}:
        award_progress(user, points=rewards["points"], xp=rewards["xp"])
    else:
        restriction = activate_restriction(
            user,
            reason=payload["reason"] or "Judgment failed.",
        )

    judgment = GoalJudgment.objects.create(
        user=user,
        quest=quest,
        goal=goal,
        reflection_text=reflection[:4000],
        verdict=verdict,
        confidence=payload["confidence"],
        points_delta=rewards["points"],
        reason=payload["reason"],
    )
    evaluate_unlocks(user)
    payload["reply"] = append_next_step_guidance(user, payload["reply"])
    SenseiMessage.objects.create(
        user=user,
        role=SenseiMessage.ROLE_ASSISTANT,
        content=payload["reply"],
    )
    profile = Profile.objects.get(user=user)
    return {
        "judgment_id": judgment.id,
        "verdict": verdict,
        "confidence": judgment.confidence,
        "points_delta": judgment.points_delta,
        "reason": judgment.reason,
        "reply": payload["reply"],
        "restriction_active": bool(restriction),
        "recovery_quest_title": restriction.recovery_quest_title if restriction else "",
        "points": profile.points,
        "xp": profile.xp,
        "level": profile.level,
        "rank": profile.rank,
    }


def status_payload(user):
    """JSON snapshot for GET /sensei/status/."""

    restriction = get_active_restriction(user)
    profile = user.profile
    profile.refresh_from_db()
    restriction_data = None
    if restriction:
        restriction_data = {
            "is_active": True,
            "penalty_tier": restriction.penalty_tier,
            "locked_features": restriction.locked_features,
            "reason": restriction.reason,
            "expires_at": restriction.expires_at.isoformat() if restriction.expires_at else None,
            "recovery_quest_title": restriction.recovery_quest_title,
            "recovery_quest_completed": restriction.recovery_quest_completed,
        }
    return {
        "restriction": restriction_data,
        "recovery_quest": (
            restriction.recovery_quest_title if restriction else None
        ),
        "turns_remaining": turns_remaining(user),
        "daily_turn_limit": daily_turn_limit(),
        "points": profile.points,
        "xp": profile.xp,
        "level": profile.level,
        "rank": profile.rank,
        "rank_progress_frozen": rank_progress_frozen(user),
    }
