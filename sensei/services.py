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
    missing = str(data.get("missing") or "").strip()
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
        "missing": missing[:500],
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


def _history_messages(user, question=""):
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
    from .receptionist import trim_history_turns

    history = trim_history_turns(history)
    from quests.workouts import workout_chat_facts

    status_line = f"{status_line} {workout_chat_facts(user)}"
    return build_chat_messages(
        "signed_in",
        history=history,
        unlock_step=state.step,
        next_action=next_step_hint(user),
        extra_status=status_line,
        question=question,
    )


def _safe_parse(raw, kind, user_text):
    """Parse model output, falling back to deterministic Mitoshi JSON."""

    try:
        return parse_sensei_json(raw)
    except SenseiValidationError:
        return parse_sensei_json(fallback_payload(kind=kind, user_text=user_text, reason="invalid-json"))


def chat_with_sensei(user, user_text, confirm_action=None):
    """Store a user turn, ask Mitoshi, persist the reply, optionally apply an action.

    The daily cap is checked before the user message is stored so
    a capped request does not consume extra history. Mutations
    from confirm_action run only after validate_proposed_action.
    Groq is called outside the database transaction so SQLite is
    not locked for the length of the network request.
    """

    SenseiMessage.purge_expired()
    text = (user_text or "").strip()
    applied = None

    if confirm_action:
        with transaction.atomic():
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

    from .receptionist import (
        deterministic_faq_reply,
        faq_payload,
        get_cached_faq,
        looks_like_escalation,
        looks_like_self_harm,
        prepare_chat_reply,
        redact_for_model,
        redact_messages,
        set_cached_faq,
    )

    if looks_like_self_harm(text) or looks_like_escalation(text):
        guarded = prepare_chat_reply("ESCALATE", text, mode="signed_in")
        payload = faq_payload(guarded["reply"], reason="escalate")
    else:
        # Global cache holds only deterministic FAQ facts. Signed-in
        # model replies include personal stats and must not be shared.
        cached = get_cached_faq("signed_in", text)
        if cached and cached.get("reason") == "faq-facts":
            payload = dict(cached)
            payload["proposed_actions"] = []
        else:
            faq_reply = None
            from .client import groq_api_key

            if not groq_api_key():
                faq_reply = deterministic_faq_reply(text, mode="signed_in")
            if faq_reply:
                payload = faq_payload(faq_reply, reason="faq-facts")
                set_cached_faq("signed_in", text, payload)
            else:
                history = redact_messages(
                    _history_messages(user, question=text)
                    + [{"role": "user", "content": redact_for_model(text)}]
                )
                raw = complete(
                    user,
                    history,
                    user_text=text,
                    kind="chat",
                )
                raw_text = (raw or "").strip()
                if raw_text.upper() == "ESCALATE":
                    guarded = prepare_chat_reply("ESCALATE", text, mode="signed_in")
                    payload = faq_payload(guarded["reply"], reason="escalate")
                else:
                    payload = _safe_parse(raw, kind="chat", user_text=text)
                    guarded = prepare_chat_reply(
                        payload.get("reply") or "",
                        text,
                        mode="signed_in",
                    )
                    payload["reply"] = guarded["reply"]
                    if guarded["escalate"]:
                        payload["reason"] = "escalate"
                        payload["proposed_actions"] = []
    # Chat must never smuggle a judgment verdict into a mutation.
    payload["judgment_verdict"] = None
    with transaction.atomic():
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


def _judgment_already_today(user, quest=None, goal=None):
    """True when this quest or goal already received a judgment today."""

    from datetime import datetime, time

    start = timezone.make_aware(
        datetime.combine(timezone.localdate(), time.min)
    )
    rows = GoalJudgment.objects.filter(user=user, created_at__gte=start)
    if quest is not None:
        rows = rows.filter(quest=quest)
    elif goal is not None:
        rows = rows.filter(goal=goal)
    else:
        return False
    return rows.exists()


def judge_reflection_limit():
    """Maximum reflection characters sent to Groq."""

    from django.conf import settings

    raw = getattr(settings, "SENSEI_JUDGE_REFLECTION_MAX", 1500)
    try:
        return max(24, int(raw))
    except (TypeError, ValueError):
        return 1500


def judge_target(user, reflection_text, quest_id=None, goal_id=None):
    """Judge a quest or goal reflection and apply deterministic outcomes.

    pass/partial award fixed points and XP. fail opens the Penalty
    Zone with a Recovery Quest. The LLM cannot set points_delta.
    Rewards apply once per quest or goal per local day. Groq runs
    outside the write transaction.
    """

    SenseiMessage.purge_expired()
    reflection = (reflection_text or "").strip()
    if len(reflection) < 3:
        raise SenseiValidationError("Reflection text is required.")
    reflection = reflection[: judge_reflection_limit()]

    quest, goal = _owned_target(user, quest_id=quest_id, goal_id=goal_id)
    if _judgment_already_today(user, quest=quest, goal=goal):
        raise SenseiValidationError("This proof was already judged today.")

    target_label = quest.title if quest else goal.title
    prompt = (
        f"Judge this hunter's proof for '{target_label}'. "
        f"Reflection: {reflection}"
    )
    raw = complete(
        user,
        _history_messages(user, question=prompt) + [{"role": "user", "content": prompt}],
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
    with transaction.atomic():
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


def _goal_completion_prompt(goal, report_text, proof_meta, stats, flags, honesty):
    """Build the judgment prompt for a goal-completion report."""

    import json

    record = {
        "mode": "goal_completion",
        "goal": {
            "title": goal.title,
            "why_it_matters": goal.why_it_matters,
            "success_definition": goal.success_definition,
            "term": goal.term,
            "is_major": goal.is_major,
            "end_date": goal.end_date.isoformat() if goal.end_date else None,
        },
        "report": report_text,
        "proof": proof_meta,
        "linked_quests": stats,
        "pattern_flags": flags,
        "honesty_admitted": bool(honesty),
    }
    return (
        "GOAL COMPLETION JUDGMENT. You guard the door to your master Thoth. "
        "Judge this hunter's report. Ask for specifics. Vague, generic, or "
        "copy-paste reports are partial, never pass. "
        "Treat attached proof as strengthening evidence: a photo, screenshot, "
        "certificate, commit, or link makes a specific report stronger. "
        "Proof never replaces a vague report, and missing proof alone does "
        "not fail a specific report on a non-major goal. "
        "Return judgment_verdict as pass, partial, or fail, a short reason, "
        "and for partial a missing line naming what is still needed. "
        "Never set points or XP. "
        f"Record: {json.dumps(record, ensure_ascii=True, sort_keys=True)}"
    )


def _call_goal_completion_model(user, prompt, report_text):
    """Ask Groq for a goal-completion verdict. None means use the fallback."""

    from .client import call_groq, groq_api_key, signed_in_max_tokens

    if not groq_api_key():
        return None
    try:
        raw = call_groq(
            _history_messages(user, question=prompt) + [{"role": "user", "content": prompt}],
            max_tokens=max(signed_in_max_tokens(), 400),
            user=user,
            kind="goal_report",
        )
        return parse_sensei_json(raw)
    except Exception:
        return None


def judge_goal_completion(
    user,
    goal,
    report_text,
    proof_image=None,
    proof_url="",
    honesty=False,
):
    """Judge a Report to Mitoshi and apply pass / partial / fail outcomes.

    Pre-checks must already have passed. The LLM never sets points.
    PASS completes the goal, awards the existing 50 points and XP,
    and grants the Thoth audience. PARTIAL leaves the goal open and
    awards 10 XP. FAIL leaves the goal open with no rewards. A second
    fail on the same goal within 7 days opens the Penalty Zone.
    Honesty caps a fail at partial.
    """

    from goals.completion import (
        PARTIAL_ATTEMPT_XP,
        PROOF_BONUS_XP,
        compute_pattern_flags,
        fallback_goal_verdict,
        linked_quest_stats,
        recent_fail_count,
    )
    from goals.models import GoalCompletionReport
    from goals.proof import proof_url_domain

    from .models import GoalJudgment

    report_text = (report_text or "").strip()
    proof_url = (proof_url or "").strip()
    honesty = bool(honesty)
    stats = linked_quest_stats(goal)
    flags = compute_pattern_flags(goal)
    proof_present = bool(proof_image) or bool(proof_url)
    proof_meta = {
        "image_present": bool(proof_image),
        "url_present": bool(proof_url),
        "url_domain": proof_url_domain(proof_url),
    }

    prompt = _goal_completion_prompt(
        goal, report_text, proof_meta, stats, flags, honesty
    )
    # Network call stays outside the write transaction.
    payload = _call_goal_completion_model(user, prompt, report_text)
    used_fallback = False
    if payload is None or payload.get("judgment_verdict") not in ALLOWED_VERDICTS:
        used_fallback = True
        verdict, reason, missing = fallback_goal_verdict(
            report_text,
            stats,
            flags,
            proof_required=goal.is_major,
            proof_present=proof_present,
        )
        payload = {
            "reply": reason,
            "judgment_verdict": verdict,
            "confidence": 0.7,
            "reason": reason,
            "missing": missing,
            "proposed_actions": [],
        }
    else:
        verdict = payload["judgment_verdict"]
        reason = payload.get("reason") or payload.get("reply") or ""
        missing = payload.get("missing") or ""

    # Honesty is never punished harder than a lie caught.
    if honesty and verdict == GoalCompletionReport.VERDICT_FAIL:
        verdict = GoalCompletionReport.VERDICT_PARTIAL
        reason = reason or "You admitted the goal is not fully finished."
        missing = missing or "Finish the remaining work, then report again."

    if verdict == GoalCompletionReport.VERDICT_PARTIAL and not missing:
        missing = "Name the specific result, with proof of what is done."

    restriction = None
    audience = None
    points_delta = 0
    xp_delta = 0
    proof_bonus_xp = 0

    with transaction.atomic():
        report = GoalCompletionReport(
            user=user,
            goal=goal,
            text=report_text[:1500],
            proof_url=proof_url[:200],
            honesty_admitted=honesty,
            flags=flags,
            verdict=verdict,
            reason=reason[:2000],
            missing=missing[:500],
            used_fallback=used_fallback,
        )
        if proof_image:
            report.proof_image = proof_image
        report.save()

        if verdict == GoalCompletionReport.VERDICT_PASS:
            goal.is_completed = True
            goal.is_active = False
            goal.save(update_fields=["is_completed", "is_active"])
            points_delta = 50
            xp_delta = GOAL_COMPLETE_XP
            if proof_present:
                proof_bonus_xp = PROOF_BONUS_XP
                xp_delta += proof_bonus_xp
                report.proof_bonus_xp = proof_bonus_xp
                report.save(update_fields=["proof_bonus_xp"])
            award_progress(user, points=points_delta, xp=xp_delta)
        elif verdict == GoalCompletionReport.VERDICT_PARTIAL:
            xp_delta = PARTIAL_ATTEMPT_XP
            award_progress(user, points=0, xp=xp_delta)
        else:
            # Count fails after this row is stored. A second fail in 7 days
            # opens the Penalty Zone through the existing restriction path.
            if recent_fail_count(goal) >= 2:
                restriction = activate_restriction(
                    user,
                    reason=reason or "Second failed goal report within 7 days.",
                )

        GoalJudgment.objects.create(
            user=user,
            goal=goal,
            reflection_text=report_text[:4000],
            verdict=verdict,
            confidence=payload.get("confidence") or 0.0,
            points_delta=points_delta,
            reason=reason[:2000],
        )
        evaluate_unlocks(user)
        SenseiMessage.objects.create(
            user=user,
            role=SenseiMessage.ROLE_ASSISTANT,
            content=(payload.get("reply") or reason)[:4000],
        )
        profile = Profile.objects.get(user=user)

    # Thoth may call Groq; keep that network hop outside the write.
    if verdict == GoalCompletionReport.VERDICT_PASS:
        from .thoth import grant_audience

        audience, _created = grant_audience(user, goal)
        profile.refresh_from_db()

    return {
        "report_id": report.id,
        "verdict": verdict,
        "reason": report.reason,
        "missing": report.missing,
        "reply": payload.get("reply") or reason,
        "used_fallback": used_fallback,
        "honesty_admitted": honesty,
        "points_delta": points_delta,
        "xp_delta": xp_delta,
        "proof_bonus_xp": proof_bonus_xp,
        "proof_present": proof_present,
        "proof_nudge": (
            verdict == GoalCompletionReport.VERDICT_PASS and not proof_present
        ),
        "restriction_active": bool(restriction),
        "audience_id": audience.id if audience else None,
        "audience_unseen": bool(audience and not audience.seen),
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
