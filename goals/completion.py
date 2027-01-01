"""Server-side pre-checks and pattern flags for goal completion reports.

Django computes these facts. The LLM may read them; it never writes
them, and it never awards points.
"""

from datetime import datetime, time, timedelta

from django.utils import timezone

from quests.models import Quest


# A goal with linked quests needs this share completed before a report.
QUEST_COMPLETION_RATIO = 0.70

# A brand-new goal cannot be reported on the same sitting.
MIN_GOAL_AGE = timedelta(hours=24)

# After a partial verdict the hunter waits this long to try again.
PARTIAL_COOLDOWN = timedelta(hours=1)

# A second fail on the same goal inside this window opens the Penalty Zone.
FAIL_WINDOW = timedelta(days=7)

# Honest-attempt XP for a partial report. Django applies this, never the LLM.
PARTIAL_ATTEMPT_XP = 10

# Extra XP when a passing report includes an image or a URL.
PROOF_BONUS_XP = 15

# Late-night window in the hunter's local timezone (Africa/Johannesburg).
LATE_NIGHT_START = time(23, 30)
LATE_NIGHT_END = time(23, 59, 59)

# Share of completed linked quests ticked in the late-night window
# that counts as a major pattern flag.
LATE_NIGHT_MAJOR_SHARE = 0.50

# Completing this many quests inside BURST_WINDOW is a burst.
BURST_COUNT = 5
BURST_WINDOW = timedelta(minutes=2)

# Fallback pass needs a report at least this long.
FALLBACK_PASS_CHARS = 120


def linked_quest_stats(goal):
    """Counts for quests and workouts linked to this goal."""

    linked = Quest.objects.filter(user=goal.user, goal=goal)
    total = linked.count()
    completed = linked.filter(is_completed=True).count()
    remaining = max(0, total - completed)
    ratio = (completed / total) if total else 1.0
    workouts = linked.filter(is_workout=True)
    workout_total = workouts.count()
    workout_completed = workouts.filter(is_completed=True).count()
    return {
        "linked_total": total,
        "linked_completed": completed,
        "linked_remaining": remaining,
        "completion_ratio": round(ratio, 3),
        "quest_threshold_met": total == 0 or ratio >= QUEST_COMPLETION_RATIO,
        "workout_total": workout_total,
        "workout_completed": workout_completed,
        "workout_remaining": max(0, workout_total - workout_completed),
    }


def goal_age_ok(goal, now=None):
    """True when the goal is at least 24 hours old."""

    now = now or timezone.now()
    created = goal.created_at
    if timezone.is_naive(created):
        created = timezone.make_aware(created)
    return (now - created) >= MIN_GOAL_AGE


def precheck_report(goal, now=None):
    """Return a system message if this goal cannot be reported yet.

    Blocks a goal younger than 24 hours, and a goal whose linked
    quests are under the 70% completion line. None means the
    hunter may submit.
    """

    now = now or timezone.now()
    if not goal_age_ok(goal, now=now):
        return (
            "[ SYSTEM ] This goal is less than 24 hours old. "
            "Mitoshi will hear the report after a full day has passed."
        )

    stats = linked_quest_stats(goal)
    if stats["linked_total"] and not stats["quest_threshold_met"]:
        remaining = stats["linked_remaining"]
        noun = "quest" if remaining == 1 else "quests"
        return (
            f"[ SYSTEM ] {remaining} linked {noun} remain. "
            f"Finish at least 70% of linked quests before reporting this goal "
            f"({stats['linked_completed']} of {stats['linked_total']} done)."
        )
    return None


def _aware_start(quest):
    """Local start datetime for a quest, using scheduled_date + start_time."""

    start = datetime.combine(quest.scheduled_date, quest.start_time)
    if timezone.is_naive(start):
        start = timezone.make_aware(start, timezone.get_current_timezone())
    return start


def compute_pattern_flags(goal):
    """Pattern flags for linked quest completions, computed in Django.

    - late_night_share: share of completed linked quests ticked
      between 23:30 and 23:59 local time
    - completed_before_start_count: quests completed before start
    - burst_of_five_in_two_minutes: 5+ completions inside 2 minutes
    """

    completed = list(
        Quest.objects.filter(
            user=goal.user,
            goal=goal,
            is_completed=True,
            completed_at__isnull=False,
        ).order_by("completed_at", "id")
    )
    completed_count = len(completed)
    late_night_count = 0
    before_start_count = 0
    stamps = []

    for quest in completed:
        local = timezone.localtime(quest.completed_at)
        clock = local.time()
        if LATE_NIGHT_START <= clock <= LATE_NIGHT_END:
            late_night_count += 1
        if local < _aware_start(quest):
            before_start_count += 1
        stamps.append(quest.completed_at)

    late_night_share = (
        (late_night_count / completed_count) if completed_count else 0.0
    )

    burst = False
    stamps.sort()
    for index, start in enumerate(stamps):
        window_count = 1
        for later in stamps[index + 1 :]:
            if later - start <= BURST_WINDOW:
                window_count += 1
            else:
                break
        if window_count >= BURST_COUNT:
            burst = True
            break

    major_flags = []
    if completed_count and late_night_share >= LATE_NIGHT_MAJOR_SHARE:
        major_flags.append("late_night_ticks")
    if before_start_count:
        major_flags.append("completed_before_start")
    if burst:
        major_flags.append("completion_burst")

    return {
        "late_night_share": round(late_night_share, 3),
        "late_night_count": late_night_count,
        "completed_before_start_count": before_start_count,
        "burst_of_five_in_two_minutes": burst,
        "completed_with_timestamp": completed_count,
        "major_flags": major_flags,
        "has_major_flags": bool(major_flags),
    }


def latest_report(goal):
    """Most recent completion report for this goal, or None."""

    return goal.completion_reports.order_by("-created_at", "-id").first()


def partial_cooldown_message(goal, now=None):
    """Block message when the last verdict was partial and 1 hour has not passed."""

    now = now or timezone.now()
    last = latest_report(goal)
    if last is None or last.verdict != last.VERDICT_PARTIAL:
        return None
    ready_at = last.created_at + PARTIAL_COOLDOWN
    if now < ready_at:
        remaining = ready_at - now
        minutes = max(1, int(remaining.total_seconds() // 60) + (1 if remaining.total_seconds() % 60 else 0))
        return (
            f"[ SYSTEM ] Mitoshi marked the last report partial. "
            f"You may report again in {minutes} minute"
            f"{'' if minutes == 1 else 's'}."
        )
    return None


def recent_fail_count(goal, now=None):
    """How many fail verdicts this goal has in the last 7 days."""

    now = now or timezone.now()
    since = now - FAIL_WINDOW
    return goal.completion_reports.filter(
        verdict="fail",
        created_at__gte=since,
    ).count()


def fallback_goal_verdict(report_text, stats, flags, proof_required, proof_present):
    """Deterministic pass/partial used when Groq cannot judge.

    Pass only when the report is long enough, the quest threshold
    is met, there are no major pattern flags, and proof is present
    when the goal requires it. Otherwise partial. Never fail.
    """

    text = (report_text or "").strip()
    if (
        len(text) >= FALLBACK_PASS_CHARS
        and stats.get("quest_threshold_met")
        and not flags.get("has_major_flags")
        and (proof_present or not proof_required)
    ):
        return (
            "pass",
            "The report is specific enough, the linked quests hold, "
            "and no major pattern flags were raised.",
            "",
        )
    missing_bits = []
    if len(text) < FALLBACK_PASS_CHARS:
        missing_bits.append("a more specific report of what you achieved")
    if not stats.get("quest_threshold_met"):
        missing_bits.append("more of the linked quests finished")
    if flags.get("has_major_flags"):
        missing_bits.append("an explanation of the unusual completion pattern")
    if proof_required and not proof_present:
        missing_bits.append("proof for this major goal")
    missing = "; ".join(missing_bits) or "clearer proof of the finished work"
    return (
        "partial",
        "The report is not yet enough to open the door to Thoth.",
        missing,
    )
