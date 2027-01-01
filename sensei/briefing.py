"""Mitoshi morning briefing: once per hunter per local day.

Django builds the quest, streak, and Penalty Zone facts. Groq may
write one cached focus line. A reload never calls Groq again.
"""

import json
import random
from datetime import time, timedelta

from django.urls import reverse
from django.utils import timezone

from goals.models import GoalCompletionReport
from quests.models import DaySchedule, Quest
from quests.scheduling import compute_schedule
from quests.workouts import (
    briefing_workout_facts,
    completed_workout_dates,
    compute_workout_streak,
    is_rest_day,
    rest_weekdays_for,
    workout_streak_for,
)

from .client import complete_briefing
from .models import MorningBriefing
from .persona import PERSONA_VERSION
from .returning import current_streak
from .services import get_active_restriction, rank_progress_frozen
from .unlocks import FEATURE_SENSEI, FEATURE_TODAY, feature_unlocked


# Session flag so the briefing can continue after the Essential pick.
SESSION_BRIEFING_CONTINUE = "morning_briefing_continue"
ESSENTIAL_PICK_PROMPT = "Which must happen today, hunter?"


# Deterministic focus line used when Groq is missing, errors, or
# returns text Mitoshi would not say.
FALLBACK_FOCUS = (
    "Hold one essential quest and finish it cleanly, hunter. "
    "Consistency is the work of this day."
)

SKIP_PREFIXES = (
    "/sensei/thoth/",
    "/admin/",
    "/static/",
)


def streak_days_label(streak):
    """Human streak count for the briefing STREAK section."""

    from quests.scheduling import streak_days_label as _label

    return _label(streak)


def greeting_for_hour(hour):
    """Short time-of-day greeting in Mitoshi's voice."""

    if 5 <= hour < 12:
        return "The morning is yours, hunter. Begin with a clear mind."
    if 12 <= hour < 17:
        return "The day is underway, hunter. Keep the next quest in view."
    if 17 <= hour < 22:
        return "Evening is here, hunter. Finish what the day still asks."
    return "The hour is late, hunter. Choose the next right action and rest after."


def _day_start_time(user, today):
    """Today's schedule start, or the default 09:30 if none exists."""

    schedule = DaySchedule.objects.filter(user=user, date=today).first()
    if schedule is None:
        return time(9, 30)
    return schedule.start_time


def _format_clock(value):
    """Phone-friendly HH:MM for a quest start time."""

    return value.strftime("%H:%M")


def quest_briefing(user, today=None):
    """Today's quest counts by tier and the next three upcoming starts."""

    today = today or timezone.localdate()
    quests = Quest.objects.filter(
        user=user,
        scheduled_date=today,
        is_enabled=True,
    )
    essential = quests.filter(category=Quest.ESSENTIAL)
    flexible = quests.filter(category=Quest.FLEXIBLE)
    optional = quests.filter(category=Quest.OPTIONAL)
    total = quests.count()
    start_time = _day_start_time(user, today)

    upcoming = []
    for category_qs in (essential, flexible, optional):
        for row in compute_schedule(category_qs, start_time):
            quest = row["quest"]
            if quest.is_completed or quest.is_failed:
                continue
            upcoming.append(
                {
                    "title": quest.title,
                    "start": row["start"],
                    "start_label": _format_clock(row["start"]),
                    "category": quest.category,
                }
            )
    upcoming.sort(key=lambda item: (item["start"], item["title"]))
    next_quests = upcoming[:3]

    if total == 0:
        summary = "No quests are set for today."
    elif total == 1:
        summary = (
            f"1 quest today: {essential.count()} essential, "
            f"{flexible.count()} flexible, {optional.count()} optional."
        )
    else:
        summary = (
            f"{total} quests today: {essential.count()} essential, "
            f"{flexible.count()} flexible, {optional.count()} optional."
        )

    return {
        "total": total,
        "essential": essential.count(),
        "flexible": flexible.count(),
        "optional": optional.count(),
        "summary": summary,
        "next_quests": next_quests,
        "empty": total == 0,
        "add_url": reverse("add_quest"),
    }


def _sanitize_focus(text):
    """Keep a Groq focus line short, in character, and free of banned words."""

    cleaned = " ".join((text or "").split())
    if not cleaned:
        return ""
    lowered = cleaned.lower()
    if "player" in lowered:
        return ""
    if "—" in cleaned or "–" in cleaned:
        cleaned = cleaned.replace("—", ",").replace("–", ",")
    # Two sentences is the ceiling. Extra clauses are dropped.
    parts = []
    buf = ""
    for char in cleaned:
        buf += char
        if char in ".!?":
            parts.append(buf.strip())
            buf = ""
            if len(parts) == 2:
                break
    if buf.strip() and len(parts) < 2:
        parts.append(buf.strip())
    clipped = " ".join(part for part in parts if part).strip()
    if len(clipped) > 240:
        clipped = clipped[:237].rstrip() + "..."
    return clipped


def parse_focus_payload(raw, fallback=FALLBACK_FOCUS):
    """Read a Groq or fallback JSON body into a safe focus line."""

    try:
        data = json.loads(raw or "")
    except (TypeError, json.JSONDecodeError):
        return fallback, True
    if not isinstance(data, dict):
        return fallback, True
    text = data.get("focus") or data.get("reply") or ""
    cleaned = _sanitize_focus(text)
    if not cleaned:
        return fallback, True
    if cleaned == fallback:
        return fallback, True
    return cleaned, False


def build_focus_messages(user, today, quests_unlocked, quest_info, streak, penalty_frozen):
    """Prompt for one cached morning focus line."""

    if quests_unlocked:
        quest_line = quest_info["summary"]
        if quest_info["next_quests"]:
            names = ", ".join(
                f"{item['start_label']} {item['title']}"
                for item in quest_info["next_quests"]
            )
            quest_line = f"{quest_line} Next: {names}."
    else:
        quest_line = "Daily Quests are still locked."

    penalty_line = (
        "Penalty Zone is active and XP is frozen."
        if penalty_frozen
        else "Penalty Zone is closed."
    )
    system = (
        f"Persona version: {PERSONA_VERSION}. "
        "You are Mitoshi Sensei. Speak with dignity and brevity. "
        "Address the hunter as hunter if you address them. "
        "Never say Player. Use no anime lines, no emojis, no em dashes. "
        "Return ONLY JSON of the form {\"focus\": str}. "
        "The focus value must be 1 or 2 short sentences."
    )
    user_msg = (
        f"Write today's focus line. Date: {today.isoformat()}. "
        f"{quest_line} Streak: {streak}. {penalty_line} "
        "Working out is the backbone of consistency."
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user_msg},
    ]


def get_or_create_briefing(user, today=None):
    """Return today's briefing row, creating an unseen cache slot if needed."""

    today = today or timezone.localdate()
    row, _created = MorningBriefing.objects.get_or_create(
        user=user,
        date=today,
        defaults={
            "focus_line": "",
            "used_fallback": False,
            "briefing_seen": False,
        },
    )
    return row


def cached_focus_line(user, today=None, quests_unlocked=True, quest_info=None, streak=0, penalty_frozen=False):
    """Return today's cached focus line, calling Groq at most once."""

    today = today or timezone.localdate()
    row = get_or_create_briefing(user, today)
    if row.focus_line:
        return row.focus_line, row.used_fallback

    if quest_info is None:
        quest_info = quest_briefing(user, today) if quests_unlocked else {
            "summary": "",
            "next_quests": [],
        }

    messages = build_focus_messages(
        user,
        today,
        quests_unlocked,
        quest_info,
        streak,
        penalty_frozen,
    )
    raw = complete_briefing(messages, fallback_text=FALLBACK_FOCUS, user=user)
    focus, used_fallback = parse_focus_payload(raw, fallback=FALLBACK_FOCUS)
    # Cache even the fallback so a reload cannot spend another Groq call.
    MorningBriefing.objects.filter(pk=row.pk, focus_line="").update(
        focus_line=focus,
        used_fallback=used_fallback,
    )
    row.refresh_from_db()
    return row.focus_line or focus, row.used_fallback


def yesterday_missed_workout(user, today):
    """True when yesterday held an unfinished enabled workout quest."""

    yesterday = today - timedelta(days=1)
    missed = Quest.objects.filter(
        user=user,
        scheduled_date=yesterday,
        is_workout=True,
        is_enabled=True,
        is_completed=False,
    )
    if not missed.exists():
        return False
    # An empty rest day stays free. A workout left unfinished on a
    # rest day still counts as a miss, matching the Penalty Zone rule.
    if is_rest_day(user, yesterday) and not missed.exists():
        return False
    return True


def peak_training_streak(user, today=None):
    """Highest workout streak this hunter has already reached."""

    today = today or timezone.localdate()
    dates = completed_workout_dates(user)
    rest = rest_weekdays_for(user)
    peak = 0
    for day in dates:
        peak = max(peak, compute_workout_streak(dates, day, rest))
    peak = max(peak, workout_streak_for(user, today))
    return peak


def remember_the_fire_needed(user, today=None):
    """True after a missed workout, an open Penalty Zone, or a broken streak."""

    today = today or timezone.localdate()
    if yesterday_missed_workout(user, today):
        return True
    if get_active_restriction(user) is not None:
        return True
    current = workout_streak_for(user, today)
    if current == 0 and peak_training_streak(user, today) >= 3:
        return True
    return False


def _proof_pass_reports(user):
    """Passed goal reports that stored proof, newest first."""

    reports = (
        GoalCompletionReport.objects.filter(
            user=user,
            verdict=GoalCompletionReport.VERDICT_PASS,
        )
        .select_related("goal")
        .order_by("-created_at", "-id")
    )
    return [row for row in reports if row.proof_present]


def remember_the_fire_line(user, today=None, rng=None):
    """REMEMBER copy from a past proof, or a completed-workout count."""

    today = today or timezone.localdate()
    reports = _proof_pass_reports(user)
    if reports:
        picker = rng.choice if rng is not None else random.choice
        report = picker(reports)
        title = ""
        if report.goal_id and report.goal is not None:
            title = report.goal.title
        title = title or "a finished goal"
        when = timezone.localtime(report.created_at).date()
        snippet = (report.text or "").strip()
        if len(snippet) > 100:
            snippet = snippet[:100].rstrip()
        date_label = when.strftime("%d %b %Y")
        line = f"You have done hard things before. {title} on {date_label}."
        return {
            "kicker": "REMEMBER",
            "line": line,
            "snippet": snippet,
            "goal_title": title,
            "date_label": date_label,
            "used_proof": True,
        }

    count = Quest.objects.filter(
        user=user,
        is_workout=True,
        is_completed=True,
    ).count()
    noun = "workout" if count == 1 else "workouts"
    line = (
        f"You have done hard things before. "
        f"{count} completed {noun} already stand in the record."
    )
    return {
        "kicker": "REMEMBER",
        "line": line,
        "snippet": "",
        "goal_title": "",
        "date_label": "",
        "used_proof": False,
    }


def todays_pick_quests(user, today=None):
    """Enabled quests for the morning Essential pick, workouts first."""

    today = today or timezone.localdate()
    quests = list(
        Quest.objects.filter(
            user=user,
            scheduled_date=today,
            is_enabled=True,
        ).order_by("order", "id")
    )
    workouts = [quest for quest in quests if quest.is_workout]
    others = [quest for quest in quests if not quest.is_workout]
    return workouts + others


def essential_pick_payload(user, today=None, row=None):
    """Pick-step data, or None when the offer is closed or unneeded."""

    today = today or timezone.localdate()
    if not feature_unlocked(user, FEATURE_TODAY):
        return None
    row = row or get_or_create_briefing(user, today)
    if row.essential_pick_recorded:
        return None
    quests = todays_pick_quests(user, today)
    if not quests:
        return None
    rows = []
    for quest in quests:
        locked = bool(quest.is_workout)
        rows.append(
            {
                "id": quest.id,
                "title": quest.title,
                "is_workout": locked,
                "checked": locked or quest.category == Quest.ESSENTIAL,
                "locked": locked,
            }
        )
    return {
        "prompt": ESSENTIAL_PICK_PROMPT,
        "quests": rows,
        "submit_url": reverse("briefing_essential_pick"),
        "skip_url": reverse("briefing_essential_pick"),
    }


def apply_essential_pick(user, selected_ids=None, skipped=False, today=None):
    """Record today's Essential pick and, unless skipped, rewrite tiers.

    Workout quests stay Essential. Ticked non-workout quests become
    Essential. Unticked non-workout quests become Flexible. Only
    quests dated today are changed. A second call the same local
    day is a no-op.
    """

    today = today or timezone.localdate()
    row = get_or_create_briefing(user, today)
    if row.essential_pick_recorded:
        return row

    if not skipped:
        selected = set()
        for raw in selected_ids or []:
            try:
                selected.add(int(raw))
            except (TypeError, ValueError):
                continue
        quests = Quest.objects.filter(
            user=user,
            scheduled_date=today,
            is_enabled=True,
        )
        for quest in quests:
            if quest.is_workout:
                if quest.category != Quest.ESSENTIAL:
                    quest.category = Quest.ESSENTIAL
                    quest.save(update_fields=["category"])
                continue
            next_category = (
                Quest.ESSENTIAL if quest.id in selected else Quest.FLEXIBLE
            )
            if quest.category != next_category:
                quest.category = next_category
                quest.save(update_fields=["category"])

    MorningBriefing.objects.filter(pk=row.pk, essential_pick_recorded=False).update(
        essential_pick_recorded=True,
        essential_pick_skipped=bool(skipped),
    )
    row.refresh_from_db()
    return row


def should_skip_briefing_path(path):
    """True on pages that must not open the briefing window."""

    path = path or ""
    return any(path.startswith(prefix) for prefix in SKIP_PREFIXES)


def build_briefing_payload(user, return_notice=None, today=None, now=None):
    """Assemble the System window payload from real hunter data."""

    today = today or timezone.localdate()
    now = now or timezone.localtime()
    quests_unlocked = feature_unlocked(user, FEATURE_TODAY)
    quest_info = quest_briefing(user, today) if quests_unlocked else None
    streak = current_streak(user, today)
    workout = briefing_workout_facts(user, today) if quests_unlocked else {
        "present": False,
        "rest_day": False,
        "prompt": "",
        "title": "",
        "time_label": "",
        "exercise_count": 0,
        "streak": 0,
    }
    restriction = get_active_restriction(user)
    penalty_frozen = rank_progress_frozen(user)
    focus_line, used_fallback = cached_focus_line(
        user,
        today,
        quests_unlocked=quests_unlocked,
        quest_info=quest_info,
        streak=streak,
        penalty_frozen=penalty_frozen,
    )
    begin_url = reverse("today_schedule") if quests_unlocked else reverse("sensei_hud")
    penalty_line = ""
    if penalty_frozen:
        title = ""
        if restriction is not None:
            title = restriction.recovery_quest_title
        penalty_line = "Penalty Zone open. XP is frozen."
        if title:
            penalty_line = f"{penalty_line} {title}."
    remember = None
    if remember_the_fire_needed(user, today):
        remember = remember_the_fire_line(user, today)
    return {
        "system_line": "[ SYSTEM ] MORNING BRIEFING",
        "greeting": greeting_for_hour(now.hour),
        "quests_unlocked": quests_unlocked,
        "quests": quest_info,
        "streak": streak,
        "streak_label": streak_days_label(streak),
        "workout": workout,
        "training_streak": workout["streak"],
        "training_streak_label": streak_days_label(workout["streak"]),
        "penalty_frozen": penalty_frozen,
        "penalty_line": penalty_line,
        "remember": remember,
        "focus_line": focus_line,
        "used_fallback": used_fallback,
        "begin_url": begin_url,
        "return_notice": return_notice,
        "date": today,
        "pick": essential_pick_payload(user, today),
    }


def consume_morning_briefing(request, return_notice=None):
    """Show the briefing once per local day, then mark it seen.

    Returns None when the hunter is logged out, Mitoshi is locked,
    the page is a Thoth audience, or today's briefing was already
    shown. The first successful render stores briefing_seen.
    """

    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return None
    if should_skip_briefing_path(getattr(request, "path", "")):
        return None
    if not feature_unlocked(user, FEATURE_SENSEI):
        return None

    today = timezone.localdate()
    row = get_or_create_briefing(user, today)
    continue_briefing = False
    session = getattr(request, "session", None)
    if session is not None:
        continue_briefing = bool(session.pop(SESSION_BRIEFING_CONTINUE, False))
        if continue_briefing:
            session.modified = True
    if row.briefing_seen and not continue_briefing:
        return None

    payload = build_briefing_payload(user, return_notice=return_notice, today=today)
    if not row.briefing_seen:
        MorningBriefing.objects.filter(pk=row.pk, briefing_seen=False).update(
            briefing_seen=True
        )
    return payload
