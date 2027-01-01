from datetime import datetime, timedelta

from django.utils import timezone


def compute_schedule(quests, day_start_time, reschedule_from=None):
    """Work out each quest's start/end time in order.

    quests must already be sorted by `order` (Quest's Meta.ordering
    does this automatically when queried normally). Disabled quests
    are skipped when advancing the clock, but are still returned so
    the page can display them (e.g. greyed out).

    Returns a list of dicts: {"quest": quest, "start": time, "end": time}
    """

    # Convert the day's start time into total minutes since
    # midnight, so we can do simple integer math
    cursor_minutes = day_start_time.hour * 60 + day_start_time.minute

    rows = []
    for quest in quests:
        # If this quest has an anchor time, jump the cursor
        # directly to it - ignoring wherever the cascade currently
        # sits, whether that's earlier or atr than the anchor
        if quest.anchor_time is not None:
            cursor_minutes = (
                quest.anchor_time.hour * 60 + quest.anchor_time.minute
            )
            
        start_minutes = cursor_minutes

        if quest.is_enabled:
            cursor_minutes += quest.duration_minutes
            end_minutes = cursor_minutes
        else:
            end_minutes = start_minutes

        rows.append({
            "quest": quest,
            "start": _minutes_to_time(start_minutes),
            "end": _minutes_to_time(end_minutes),
        })

    return rows


def _minutes_to_time(total_minutes):
    """Convert an integer minute count into a datetime.time object,
    wrapping past midnight if the schedule runs past 24 hours."""

    total_minutes = int(total_minutes) % (24 * 60)
    hours, minutes = divmod(total_minutes, 60)
    return datetime.min.time().replace(hour=hours, minute=minutes)


def quest_end_datetime(scheduled_date, start_time, end_time):
    """Turn a quest's date and clock times into an aware end datetime.

    Start and end are stored as clock times, so a block that runs
    past midnight comes back from compute_schedule() with an end
    earlier than (or equal to) its start. In that case the end
    belongs to the next calendar day relative to scheduled_date.

    The result is localized with Django's current time zone
    (Africa/Johannesburg when USE_TZ is on), matching localdate()
    and localtime() elsewhere in the app.
    """

    end_date = scheduled_date
    # Equal times also wrap: a 24-hour block ends at the same
    # clock reading on the following day.
    if end_time <= start_time:
        end_date = scheduled_date + timedelta(days=1)

    naive_end = datetime.combine(end_date, end_time)
    if timezone.is_naive(naive_end):
        return timezone.make_aware(naive_end)
    return naive_end


def is_quest_overdue(scheduled_date, start_time, end_time, now=None):
    """Return True when now is strictly after the quest's real end.

    now defaults to the current local time. A naive now is treated
    as local time in the active Django time zone.
    """

    if now is None:
        now = timezone.localtime()
    elif timezone.is_naive(now):
        now = timezone.make_aware(now)

    return now > quest_end_datetime(scheduled_date, start_time, end_time)


def attach_quest_end_datetimes(rows, scheduled_date):
    """Stamp each compute_schedule() row with its aware end datetime."""

    for row in rows:
        row["end_at"] = quest_end_datetime(
            scheduled_date, row["start"], row["end"]
        )
    return rows


def compute_streak(cleared_dates, today):
    """Count consecutive cleared days ending today, walking backward.

    Kept for callers that still pass a cleared-date set. The live
    daily streak now uses essential_streak_for(), which counts a
    day only when every Essential quest scheduled that day is done.
    """

    # Running count of consecutive cleared days found so far
    streak = 0

    # Start checking from today and walk backward one day at a time
    cursor = today

    # Keep counting as long as each day we check was marked cleared
    while cursor in cleared_dates:
        streak += 1
        cursor -= timedelta(days=1)

    return streak


def compute_highest_streak(cleared_dates):
    """Longest run of consecutive cleared days, any time in the past.

    Unlike compute_streak, this does not have to end today. A gap
    of one or more days starts a new run. An empty set returns 0.
    """

    if not cleared_dates:
        return 0

    # Sort so each date is compared only to the one before it.
    ordered = sorted(cleared_dates)
    best = 1
    current = 1

    for previous, current_date in zip(ordered, ordered[1:]):
        if current_date - previous == timedelta(days=1):
            current += 1
            if current > best:
                best = current
        else:
            # Gap: this date starts a new run.
            current = 1

    return best


def streak_days_label(streak):
    """Human streak count matching the briefing STREAK section."""

    count = max(0, int(streak or 0))
    if count == 1:
        return "1 day"
    return f"{count} days"


def essential_quest_counts_as_done(quest):
    """True when this Essential quest should not break the day streak.

    Completed quests count. A workout whose only unfinished
    exercises are pain-flagged also counts, matching the Penalty
    Zone skip. A workout that is ready to complete counts even if
    the hunter has not tapped Complete yet.
    """

    if quest is None:
        return False
    if quest.is_completed:
        return True
    if not quest.is_workout:
        return False
    from .toughness import workout_blocked_only_by_pain

    if workout_blocked_only_by_pain(quest):
        return True
    return quest.workout_ready_to_complete()


def essential_quests_for_day(user, day):
    """Enabled Essential quests scheduled for this hunter on `day`."""

    from .models import Quest

    return Quest.objects.filter(
        user=user,
        scheduled_date=day,
        is_enabled=True,
        category=Quest.ESSENTIAL,
    )


def unfinished_essential_quests(user, day):
    """Essential quests on `day` that still block the daily streak."""

    return [
        quest
        for quest in essential_quests_for_day(user, day)
        if not essential_quest_counts_as_done(quest)
    ]


def unfinished_essential_count(user, day):
    """How many Essential quests on `day` are still unfinished."""

    return len(unfinished_essential_quests(user, day))


def day_counts_for_essential_streak(user, day):
    """True when this day adds one to the daily streak.

    A day counts only when it had at least one Essential quest and
    every one of those quests is done. Empty days hold the streak
    without adding to it.
    """

    quests = list(essential_quests_for_day(user, day))
    if not quests:
        return False
    return all(essential_quest_counts_as_done(quest) for quest in quests)


def day_holds_essential_streak(user, day):
    """True when this day does not break the daily streak.

    Rest days are free. Days with zero Essential quests also hold.
    A training day holds only when every Essential is done.
    """

    from .workouts import is_rest_day

    if unfinished_essential_count(user, day) == 0:
        return True
    return is_rest_day(user, day)


def _hunter_start_date(user):
    """Local calendar date the hunter's account began."""

    from django.utils import timezone

    joined = getattr(user, "date_joined", None)
    if joined is None:
        return None
    if timezone.is_aware(joined):
        return timezone.localtime(joined).date()
    return joined.date() if hasattr(joined, "date") else joined


def _streak_walk_start(user, today):
    """Earliest date the daily streak should inspect."""

    from .models import Quest

    start = _hunter_start_date(user) or today
    earliest = (
        Quest.objects.filter(user=user)
        .order_by("scheduled_date")
        .values_list("scheduled_date", flat=True)
        .first()
    )
    if earliest is not None and earliest < start:
        return earliest
    return start


def essential_streak_for(user, today=None):
    """Current daily streak from Essential completion, walking backward.

    Rest days and days with no Essential quests hold the run
    without adding to it. If today still has unfinished Essentials
    on a training day, the count starts from yesterday so a morning
    view can show a live run.
    """

    from django.utils import timezone

    today = today or timezone.localdate()
    start = _streak_walk_start(user, today)
    if day_holds_essential_streak(user, today):
        cursor = today
    else:
        cursor = today - timedelta(days=1)

    streak = 0
    for _ in range(4000):
        if cursor < start:
            break
        if day_counts_for_essential_streak(user, cursor):
            streak += 1
            cursor -= timedelta(days=1)
            continue
        if day_holds_essential_streak(user, cursor):
            cursor -= timedelta(days=1)
            continue
        break
    return streak


def highest_essential_streak_for(user, today=None):
    """Longest Essential-day streak this hunter has already reached."""

    from django.utils import timezone

    today = today or timezone.localdate()
    start = _streak_walk_start(user, today)
    best = 0
    current = 0
    cursor = start
    for _ in range(4000):
        if cursor > today:
            break
        if day_counts_for_essential_streak(user, cursor):
            current += 1
            if current > best:
                best = current
        elif day_holds_essential_streak(user, cursor):
            pass
        else:
            current = 0
        cursor += timedelta(days=1)
    return best


def streak_reset_line(user, today=None):
    """System line for Today when yesterday broke the daily streak."""

    from django.utils import timezone

    today = today or timezone.localdate()
    yesterday = today - timedelta(days=1)
    start = _streak_walk_start(user, today)
    if yesterday < start:
        return ""
    if day_holds_essential_streak(user, yesterday):
        return ""
    count = unfinished_essential_count(user, yesterday)
    if count <= 0:
        return ""
    noun = "quest" if count == 1 else "quests"
    return (
        f"[ SYSTEM ] Streak reset: {count} Essential {noun} "
        "left unfinished yesterday."
    )


def compute_progress(quests):
    """
    Work out total scheduled minutes vs completed minutes.

    Only enabled quests count toward the total - a disabled quest
    isn't part of todays plan, so it shouldnt affect the bar.
    Returns a dict with total_minutes, completed_minutes, 
    and percent (0-100, rounded to a whole number)
    """

    total_minutes = 0
    completed_minutes = 0

    for quest in quests:
        if not quest.is_enabled or quest.is_failed:
            # Skip disabled quests entirely - they don't count
            # toward the schedule at all.
            continue

        total_minutes += quest.duration_minutes

        if quest.is_completed:
            completed_minutes += quest.duration_minutes

    # Avoid a divide-by-zero if there are no scheduled quests yet.
    if total_minutes == 0:
        percent = 0
    else:
        percent = round((completed_minutes / total_minutes) * 100)

    return {
        "total_minutes": total_minutes,
        "completed_minutes": completed_minutes,
        "percent": percent,
    }



