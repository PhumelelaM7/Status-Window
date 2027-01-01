"""Views for the quests app: the daily schedule, quest CRUD and
actions (complete, reorder, enable/disable, reschedule, fail,
notes, daily report), and day-level actions (clear day, start my
day, day notes, start time) — all scoped to the logged-in user
via request.user.
"""

from datetime import timedelta, datetime
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.contrib import messages
from django.http import JsonResponse
from .models import Exercise, Quest, DaySchedule, QuestExercise
from .forms import QuestForm
from .scheduling import (
    attach_quest_end_datetimes,
    compute_schedule,
    compute_streak,
    compute_progress,
)
from .workouts import (
    NO_TRAINING_PROMPT,
    REST_DAY_PROMPT,
    create_mobility_session,
    has_workout_quest_today,
    is_rest_day,
    sync_quest_exercises,
    workout_streak_for,
)
from .toughness import (
    accept_one_more,
    decline_one_more,
    mark_one_more_done,
    maybe_award_hard_thing_first,
    quest_detail_context,
    reverse_hard_thing_first,
    toggle_pain_flag,
)


def _exercise_form_rows(selected_ids=None, existing_links=None, post_data=None):
    """Rows for the add/edit workout picker, with dose defaults."""

    selected = {str(item) for item in (selected_ids or [])}
    existing_links = existing_links or {}
    rows = []
    for exercise in Exercise.objects.all():
        link = existing_links.get(exercise.id)
        sets = exercise.default_sets
        reps = exercise.default_reps
        seconds = exercise.default_seconds
        if link is not None:
            sets = link.sets
            reps = link.reps
            seconds = link.seconds
        if post_data is not None:
            sets = post_data.get(f"sets_{exercise.id}") or sets
            if exercise.default_seconds:
                seconds = post_data.get(f"seconds_{exercise.id}") or seconds
            else:
                reps = post_data.get(f"reps_{exercise.id}") or reps
        rows.append(
            {
                "exercise": exercise,
                "selected": str(exercise.id) in selected,
                "sets": sets,
                "reps": reps,
                "seconds": seconds,
            }
        )
    return rows
from sensei.unlocks import (
    FEATURE_EXTRAS,
    FEATURE_FOCUS,
    FEATURE_TODAY,
    require_feature,
)
from sensei.intro import should_show_intro
from sensei.welcome import welcome_context


# Practical first-day pack for brand-new accounts. All three are
# Essential and flagged for the Report button so that control works
# as soon as the user lands on the live schedule.
STARTER_QUESTS = (
    {"title": "Plan today's top priority", "duration_minutes": 15},
    {"title": "Deep work block", "duration_minutes": 60},
    {"title": "End-of-day review", "duration_minutes": 15},
)


def mark_quest_complete(quest, user):
    """Mark one quest complete and award its points, once.

    Shared by the per-quest toggle and the daily report so both
    paths set is_completed, stamp completed_at, and add the same
    10 points. Returns False when the quest was already complete,
    so a second call cannot award the points again. Does not look
    at is_failed — the caller decides which quests are eligible.
    """

    if quest.is_completed:
        return False

    # Workout quests stay open until every linked exercise is ticked.
    if not quest.workout_ready_to_complete():
        return False

    quest.is_completed = True
    quest.completed_at = timezone.now()
    quest.save()

    # 10 points for a completion. Only reached when the quest
    # was not already complete, so points cannot be awarded twice.
    user.profile.adjust_points(10)
    # Matching XP keeps Status rank/level in step with ordinary clears.
    from sensei.services import QUEST_COMPLETE_XP, award_progress
    award_progress(user, xp=QUEST_COMPLETE_XP)
    maybe_award_hard_thing_first(quest, user)
    return True


def today_schedule(request, year=None, month=None, day=None):
    """Show all quests scheduled for a given day, in computed order.

    If year/month/day aren't provided (the plain "/" URL), defaults
    to today. When provided, they come from the URL as strings via
    the date converter, letting us view any past or future day.
    Every query here is scoped to request.user so each account only
    ever sees and creates its own data.

    Anonymous visitors hitting "/" meet Mitoshi's scripted welcome
    instead of the login form. Dated boards still require login.
    """

    if not request.user.is_authenticated:
        if year is None and month is None and day is None:
            context = welcome_context()
            context["show_intro"] = should_show_intro(request)
            return render(request, "sensei/welcome.html", context)
        return redirect("sensei_welcome")

    from sensei.unlocks import feature_unlocked, lock_message_for

    if not feature_unlocked(request.user, FEATURE_TODAY):
        messages.error(request, lock_message_for(FEATURE_TODAY))
        return redirect("sensei_hud")

    # Work out which date this page is actually showing
    if year and month and day:
        viewed_date = timezone.datetime(
            year=year, month=month, day=day
        ).date()
    else:
        viewed_date = timezone.localdate()

    # get_or_create includes user=request.user, so each account
    # gets its own independent DaySchedule per date
    day_schedule, _ = DaySchedule.objects.get_or_create(
        date=viewed_date, user=request.user
    )

    # Whether the page currently being viewed is actually today
    is_today_view = viewed_date == timezone.localdate()

    # Filtered to this user's own quests only
    quests = Quest.objects.filter(
        scheduled_date=viewed_date, user=request.user
    )

    # Water ring: each category gets its own independent schedule,
    # all starting from the same day start time. This keeps
    # Essential, Flexibe, and Otional from competing for the
    # same time slots - they're seperate commitents, not one list.
    essential_quests = quests.filter(category=Quest.ESSENTIAL)
    flexible_quests = quests.filter(category=Quest.FLEXIBLE)
    optional_quests = quests.filter(category=Quest.OPTIONAL)

    essential_rows = compute_schedule(
        essential_quests, day_schedule.start_time
    )
    flexible_rows = compute_schedule(
        flexible_quests, day_schedule.start_time
    )
    optional_rows = compute_schedule(
        optional_quests, day_schedule.start_time
    )

    # The overdue watcher needs a real end instant. Clock times
    # alone cannot tell 01:00 tonight from 01:00 this morning.
    attach_quest_end_datetimes(essential_rows, viewed_date)
    attach_quest_end_datetimes(flexible_rows, viewed_date)
    attach_quest_end_datetimes(optional_rows, viewed_date)

    def _done_total(rows):
        """Count completed quests against the category's full list."""
        total = len(rows)
        done = sum(1 for row in rows if row["quest"].is_completed)
        return done, total

    essential_done, essential_total = _done_total(essential_rows)
    flexible_done, flexible_total = _done_total(flexible_rows)
    optional_done, optional_total = _done_total(optional_rows)


    # Compute today's progress from this user's quests only
    progress = compute_progress(quests)

    # First-run vs returning-user UI: overall quest count decides
    # whether today shows the welcome card or the Start My Day gate.
    # Day-level count drives progressive disclosure of empty chrome.
    has_any_quests = Quest.objects.filter(user=request.user).exists()
    total_quests_today = quests.count()
    show_first_run_welcome = (
        is_today_view
        and not has_any_quests
        and not day_schedule.day_started
    )

    # Build the set of cleared dates, scoped to this user only —
    # someone else's streak shouldn't affect yours
    cleared_dates = set(
        DaySchedule.objects.filter(
            is_cleared=True, user=request.user
        ).values_list("date", flat=True)
    )

    # Streak is always computed from actual today, not the day
    # being viewed — browsing to a past day shouldn't change it
    streak = compute_streak(cleared_dates, timezone.localdate())
    workout_streak = workout_streak_for(request.user, timezone.localdate())
    rest_day_today = is_today_view and is_rest_day(request.user, viewed_date)
    missing_workout = (
        is_today_view
        and day_schedule.day_started
        and not has_workout_quest_today(request.user, viewed_date)
    )
    show_no_training_prompt = missing_workout and not rest_day_today
    show_rest_day_prompt = missing_workout and rest_day_today

    # Precompute yesterday/tomorrow so the template can just link
    # to them directly, without doing date math in the template
    previous_date = viewed_date - timedelta(days=1)
    next_date = viewed_date + timedelta(days=1)

    context = {
        "today": viewed_date,
        "day_schedule": day_schedule,
        "essential_rows": essential_rows,
        "flexible_rows": flexible_rows,
        "optional_rows": optional_rows,
        "progress": progress,
        "streak": streak,
        "workout_streak": workout_streak,
        "show_no_training_prompt": show_no_training_prompt,
        "show_rest_day_prompt": show_rest_day_prompt,
        "no_training_prompt": NO_TRAINING_PROMPT,
        "rest_day_prompt": REST_DAY_PROMPT,
        "previous_date": previous_date,
        "next_date": next_date,
        "is_today": is_today_view,
        "has_any_quests": has_any_quests,
        "total_quests_today": total_quests_today,
        "show_first_run_welcome": show_first_run_welcome,
        "points": request.user.profile.points,
        "essential_done": essential_done,
        "essential_total": essential_total,
        "flexible_done": flexible_done,
        "flexible_total": flexible_total,
        "optional_done": optional_done,
        "optional_total": optional_total,
        # First-run form defaults to the real clock time so a new
        # quest is not already overdue when the account is created
        # later in the day.
        # Match the awakening mockup default; the user can still change it.
        "welcome_start_time": "09:30",
    }

    return render(request, "quests/today.html", context)


@require_feature(FEATURE_TODAY)
def add_quest(request):
    """Show a form to add a new quest, and save it on submission.

    The QuestForm is given the logged-in user so its goal dropdown
    only lists that user's own goals, and the new quest is
    explicitly assigned to request.user before saving.
    """

    if request.method == "POST":
        form = QuestForm(request.POST, user=request.user)

        if form.is_valid():
            # Don't save to the database yet — commit=False gives
            # us the Quest object so we can set fields before saving
            quest = form.save(commit=False)

            # Assign ownership to the currently logged-in user
            quest.user = request.user

            # Find the highest existing order value for this user's
            # quests on this date, so the new quest lands at the end
            existing = Quest.objects.filter(
                scheduled_date=quest.scheduled_date,
                user=request.user,
            ).order_by("-order").first()

            quest.order = (existing.order + 1) if existing else 0
            quest.save()
            links = sync_quest_exercises(quest, request.POST)
            if quest.is_workout and not links:
                quest.delete()
                messages.error(
                    request,
                    "Pick at least one exercise for a workout quest.",
                )
                return render(
                    request,
                    "quests/add_quest.html",
                    {
                        "form": form,
                        "exercise_rows": _exercise_form_rows(
                            selected_ids=request.POST.getlist("exercise_ids"),
                            post_data=request.POST,
                        ),
                    },
                )

            return redirect("today_schedule")
    else:
        form = QuestForm(user=request.user)

    return render(
        request,
        "quests/add_quest.html",
        {
            "form": form,
            "exercise_rows": _exercise_form_rows(),
        },
    )


@require_feature(FEATURE_TODAY)
def clear_day(request):
    """Mark today cleared, but only if every enabled quest is done.

    Disabled quests don't count — they're not part of today's plan.
    If anything enabled is still incomplete, we don't clear the day;
    the template shows a hint instead. Scoped to request.user.
    """

    if request.method == "POST":
        today = timezone.localdate()

        day_schedule, _ = DaySchedule.objects.get_or_create(
            date=today, user=request.user
        )

        # If the day is already cleared, treat this as "undo" —
        # always allowed, regardless of completion state
        if day_schedule.is_cleared:
            day_schedule.is_cleared = False
            day_schedule.save()
            return redirect("today_schedule")

        # Check whether every enabled quest for today (this user
        # only) is completed
        incomplete_count = Quest.objects.filter(
            scheduled_date=today,
            user=request.user,
            is_enabled=True,
            is_completed=False,
        ).count()

        if incomplete_count == 0:
            day_schedule.is_cleared = True
            day_schedule.save()

        # If incomplete_count > 0, we simply don't clear — the
        # template explains why, based on is_cleared staying False

    return redirect("today_schedule")


@require_feature(FEATURE_TODAY)
def toggle_quest_complete(request, quest_id):
    """Toggle a single quest's is_completed flag on or off.

    Filtering by user=request.user prevents one user from
    completing another user's quest, even if they guessed its ID.
    """

    if request.method == "POST":
        quest = get_object_or_404(Quest, id=quest_id, user=request.user)

        if quest.is_completed:
            # Undoing completion clears the stamp and takes the
            # points back. The shared helper only handles the
            # complete direction, so the undo stays here.
            quest.is_completed = False
            quest.completed_at = None
            quest.save()
            request.user.profile.adjust_points(-10)
            from sensei.services import QUEST_COMPLETE_XP, award_progress
            award_progress(request.user, xp=-QUEST_COMPLETE_XP)
            reverse_hard_thing_first(quest, request.user)
        else:
            if not mark_quest_complete(quest, request.user):
                messages.error(
                    request,
                    "Tick every exercise before completing this workout.",
                )
                return redirect("quest_detail", quest_id=quest.id)

        # Redirect back to whichever day this quest belongs to
        return redirect(
            "today_schedule_dated",
            year=quest.scheduled_date.year,
            month=quest.scheduled_date.month,
            day=quest.scheduled_date.day,
        )

    return redirect("today_schedule")


@require_feature(FEATURE_TODAY)
def move_quest(request, quest_id, direction):
    """Move a quest one position up or down in its day's order.

    direction should be the string "up" or "down". Moving works by
    swapping this quest's order value with whichever neighboring
    quest currently sits in that direction. Siblings are limited to
    this user's own quests on the same date.
    """

    if request.method == "POST":
        quest = get_object_or_404(Quest, id=quest_id, user=request.user)

        # Only this user's quests on this date are eligible siblings
        siblings = list(
            Quest.objects.filter(
                scheduled_date=quest.scheduled_date,
                user=request.user,
            )
        )

        current_index = siblings.index(quest)

        if direction == "up" and current_index > 0:
            neighbor = siblings[current_index - 1]
        elif direction == "down" and current_index < len(siblings) - 1:
            neighbor = siblings[current_index + 1]
        else:
            neighbor = None

        if neighbor:
            # Swap the two order values via tuple assignment
            quest.order, neighbor.order = neighbor.order, quest.order
            quest.save()
            neighbor.save()

        return redirect(
            "today_schedule_dated",
            year=quest.scheduled_date.year,
            month=quest.scheduled_date.month,
            day=quest.scheduled_date.day,
        )

    return redirect("today_schedule")


@require_feature(FEATURE_TODAY)
def toggle_quest_enabled(request, quest_id):
    """Toggle a single quest's is_enabled flag on or off.

    A disabled quest stays in the database and is still visible on
    the schedule, but doesn't take up time in compute_schedule() or
    count toward compute_progress()'s totals.
    """

    if request.method == "POST":
        quest = get_object_or_404(Quest, id=quest_id, user=request.user)

        quest.is_enabled = not quest.is_enabled
        quest.save()

        return redirect(
            "today_schedule_dated",
            year=quest.scheduled_date.year,
            month=quest.scheduled_date.month,
            day=quest.scheduled_date.day,
        )

    return redirect("today_schedule")


@require_feature(FEATURE_TODAY)
def reschedule_quest(request, quest_id):
    """Move a single quest to a different date and/or start time.

    Setting anchor_time (rather than just start_time) is what
    actually makes the new time "stick" in compute_schedule().
    """

    quest = get_object_or_404(Quest, id=quest_id, user=request.user)

    if request.method == "POST":
        new_date_str = request.POST.get("new_date")
        new_time_str = request.POST.get("new_time")

        if new_date_str and new_time_str:
            # Parse the submitted "YYYY-MM-DD" and "HH:MM" strings
            # into real date/time objects
            new_date = datetime.strptime(
                new_date_str, "%Y-%m-%d"
            ).date()
            new_time = datetime.strptime(
                new_time_str, "%H:%M"
            ).time()

            quest.scheduled_date = new_date
            quest.start_time = new_time

            # Pin the quest to this exact time — this is what
            # compute_schedule() actually reads when placing it
            quest.anchor_time = new_time

            # Rescheduling a quest also un-fails it, since the user
            # is actively giving it a new place on the schedule
            quest.is_failed = False

            # Find the highest order value already used on the
            # target date (for this user), so the moved quest lands
            # at the end of that day's list
            existing = Quest.objects.filter(
                scheduled_date=new_date,
                user=request.user,
            ).exclude(id=quest.id).order_by("-order").first()

            quest.order = (existing.order + 1) if existing else 0
            quest.save()

        return redirect(
            "today_schedule_dated",
            year=quest.scheduled_date.year,
            month=quest.scheduled_date.month,
            day=quest.scheduled_date.day,
        )

    # GET request: show a small form asking which date/time to move to
    return render(
        request, "quests/reschedule_quest.html", {"quest": quest}
    )


@require_feature(FEATURE_TODAY)
def mark_quest_failed(request, quest_id):
    """Permanently mark a quest as failed.

    Called when the user dismisses the "you missed this" prompt
    without rescheduling. A failed quest stays visible (greyed out)
    but no longer counts as something still to complete. Returns
    JSON since this is called from JavaScript in the background.
    """

    if request.method == "POST":
        quest = get_object_or_404(Quest, id=quest_id, user=request.user)

        # Only mark as failed if it isn't already completed
        if not quest.is_completed:
            quest.is_failed = True
            quest.save()

    return JsonResponse({"status": "ok"})


@require_feature(FEATURE_TODAY)
def update_quest_notes(request, quest_id):
    """Save a quest's notes text.

    Uses the same POST-only safety pattern as our other quest
    actions. Redirects back to whichever day the quest belongs to.
    """

    if request.method == "POST":
        quest = get_object_or_404(Quest, id=quest_id, user=request.user)

        # .get() with a default of "" avoids a crash if the notes
        # field was somehow submitted empty or missing entirely
        quest.notes = request.POST.get("notes", "")
        quest.save()

        return redirect(
            "today_schedule_dated",
            year=quest.scheduled_date.year,
            month=quest.scheduled_date.month,
            day=quest.scheduled_date.day,
        )

    return redirect("today_schedule")


@require_feature(FEATURE_EXTRAS)
def update_day_notes(request, year, month, day):
    """Save the general notes for a specific day.

    Unlike quest notes, this always operates on a specific date
    passed in via the URL — matching how the schedule page itself
    can show any day, not just today. Scoped to request.user.
    """

    if request.method == "POST":
        viewed_date = timezone.datetime(
            year=year, month=month, day=day
        ).date()

        day_schedule, _ = DaySchedule.objects.get_or_create(
            date=viewed_date, user=request.user
        )

        day_schedule.notes = request.POST.get("notes", "")
        day_schedule.save()

        return redirect(
            "today_schedule_dated",
            year=viewed_date.year,
            month=viewed_date.month,
            day=viewed_date.day,
        )

    return redirect("today_schedule")


@require_feature(FEATURE_TODAY)
def set_start_time(request, year, month, day):
    """Set a day's start time to one of a few quick preset values.

    Used by quick-select buttons as a faster alternative to typing.
    Scoped to request.user.
    """

    if request.method == "POST":
        viewed_date = timezone.datetime(
            year=year, month=month, day=day
        ).date()

        new_time_str = request.POST.get("start_time")

        if new_time_str:
            new_time = datetime.strptime(
                new_time_str, "%H:%M"
            ).time()

            day_schedule, _ = DaySchedule.objects.get_or_create(
                date=viewed_date, user=request.user
            )
            day_schedule.start_time = new_time
            day_schedule.save()

        return redirect(
            "today_schedule_dated",
            year=viewed_date.year,
            month=viewed_date.month,
            day=viewed_date.day,
        )

    return redirect("today_schedule")


@require_feature(FEATURE_EXTRAS)
def report_daily_quests(request):
    """Mark today's flagged daily quests complete in one step.

    POST only. Quests are chosen by is_daily_report rather than
    by title, and only this user's quests for today's date are
    considered. Already-complete quests stay complete (and keep
    their points); failed quests are skipped. Nothing is created,
    and the day is not cleared. GET redirects without changes.
    """

    if request.method == "POST":
        today = timezone.localdate()

        # Already-complete and failed quests are excluded here so
        # we never flip them or award the 10 points twice.
        quests = Quest.objects.filter(
            user=request.user,
            scheduled_date=today,
            is_daily_report=True,
            is_completed=False,
            is_failed=False,
        )

        completed = 0
        for quest in quests:
            if mark_quest_complete(quest, request.user):
                completed += 1

        if completed == 1:
            messages.success(request, "Reported 1 daily quest.")
        elif completed > 1:
            messages.success(
                request, f"Reported {completed} daily quests."
            )
        else:
            messages.info(
                request, "No daily quests left to report."
            )

    return redirect("today_schedule")


def _mark_today_started(user, start_time=None):
    """Mark today's DaySchedule as started for this user.

    Used by the first-run welcome actions so a brand-new account
    lands on the live schedule instead of the Start My Day gate.
    start_time is optional: the quick-start form and starter pack
    both supply one so the live schedule begins at a real time.
    """

    today = timezone.localdate()
    day_schedule, _ = DaySchedule.objects.get_or_create(
        date=today, user=user
    )
    if start_time is not None:
        day_schedule.start_time = start_time
    day_schedule.day_started = True
    day_schedule.save()
    return day_schedule


@require_feature(FEATURE_TODAY)
def quick_start_first_quest(request):
    """Create a brand-new user's first Essential quest and start today.

    POST only. Sets the day's start time, creates one Essential
    quest for today, and marks day_started so the next page is the
    live schedule. GET redirects without changing anything.
    """

    if request.method != "POST":
        return redirect("today_schedule")

    title = (request.POST.get("title") or "").strip()
    start_time_str = request.POST.get("start_time") or ""
    duration_str = request.POST.get("duration_minutes") or "30"

    if not title:
        messages.error(request, "Give your first quest a title.")
        return redirect("today_schedule")

    try:
        start_time = datetime.strptime(start_time_str, "%H:%M").time()
    except ValueError:
        messages.error(request, "Pick a valid start time.")
        return redirect("today_schedule")

    try:
        duration_minutes = int(duration_str)
    except (TypeError, ValueError):
        duration_minutes = 0

    if duration_minutes < 1:
        messages.error(request, "Duration must be at least 1 minute.")
        return redirect("today_schedule")

    today = timezone.localdate()
    _mark_today_started(request.user, start_time=start_time)

    Quest.objects.create(
        user=request.user,
        title=title,
        category=Quest.ESSENTIAL,
        scheduled_date=today,
        duration_minutes=duration_minutes,
        start_time=start_time,
        order=0,
        is_daily_report=True,
    )

    return redirect("today_schedule")


@require_feature(FEATURE_TODAY)
def load_starter_quests(request):
    """Create three Essential starter quests for today and start the day.

    POST only. GET redirects without creating quests or starting
    the day. If this user already has any quests, the pack is not
    loaded again.
    """

    if request.method != "POST":
        return redirect("today_schedule")

    # Returning users already have a board; do not dump starters
    # on top of their existing quests.
    if Quest.objects.filter(user=request.user).exists():
        return redirect("today_schedule")

    today = timezone.localdate()
    # Match Start My Day: capture the real current time so the
    # starter quests are not already overdue later in the day.
    _mark_today_started(
        request.user,
        start_time=timezone.localtime().time(),
    )

    for index, starter in enumerate(STARTER_QUESTS):
        Quest.objects.create(
            user=request.user,
            title=starter["title"],
            category=Quest.ESSENTIAL,
            scheduled_date=today,
            duration_minutes=starter["duration_minutes"],
            order=index,
            is_daily_report=True,
        )

    return redirect("today_schedule")


@require_feature(FEATURE_TODAY)
def start_my_day(request):
    """Commit to starting today, capturing the real current time.

    This only ever applies to the actual current day. Once set,
    day_started and start_time are treated as locked for returning
    users. First-run welcome actions also start the day, so a new
    account can skip this gate. Scoped to request.user.
    """

    if request.method == "POST":
        today = timezone.localdate()

        day_schedule, _ = DaySchedule.objects.get_or_create(
            date=today, user=request.user
        )

        # Only act if the day hasn't already been started
        if not day_schedule.day_started:
            day_schedule.start_time = timezone.localtime().time()
            day_schedule.day_started = True
            day_schedule.save()

    return redirect("today_schedule")


@require_feature(FEATURE_TODAY)
def unlink_quest_from_goal(request, quest_id):
    """Remove a quest's link to its goal, without deleting the quest.

    The quest stays exactly where it is on its scheduled day — it
    just becomes a plain, goal-less quest afterward.
    """

    if request.method == "POST":
        quest = get_object_or_404(Quest, id=quest_id, user=request.user)

        # Remember which goal it was linked to, to redirect back
        goal_id = quest.goal_id

        quest.goal = None
        quest.save()

        if goal_id:
            return redirect("goal_detail", goal_id=goal_id)

    return redirect("today_schedule")


@require_feature(FEATURE_FOCUS)
def focus_quest(request, quest_id):
    """Show a distraction-free focus screen for a single quest.

    This is the Fire ring's "Execution Mode" — everything except
    the current objective and its countdown is hidden, so the user
    can commit fully to one thing at a time.
    """

    quest = get_object_or_404(Quest, id=quest_id, user=request.user)

    from sensei.services import focus_perks_locked
    if focus_perks_locked(request.user):
        messages.error(
            request,
            "[ PENALTY ZONE ] Focus perks are locked until the Recovery Quest is complete.",
        )
        return redirect("sensei_hud")

    return render(request, "quests/focus.html", {"quest": quest})


def _owned_quest(request, quest_id):
    """Load a quest that belongs to this hunter, or 404."""

    return get_object_or_404(Quest, id=quest_id, user=request.user)


@require_feature(FEATURE_TODAY)
def quest_detail(request, quest_id):
    """Show one quest, and the exercise rows when it is a workout."""

    quest = _owned_quest(request, quest_id)
    items = list(quest.workout_items()) if quest.is_workout else []
    done_count = sum(1 for item in items if item.is_done or item.pain_flagged)
    context = {
        "quest": quest,
        "workout_items": items,
        "workout_done": done_count,
        "workout_total": len(items),
        "workout_ready": quest.workout_ready_to_complete(),
    }
    if quest.is_workout:
        context.update(quest_detail_context(quest))
    return render(request, "quests/quest_detail.html", context)


@require_feature(FEATURE_TODAY)
def edit_quest(request, quest_id):
    """Edit a quest and, when it is a workout, its ordered exercises."""

    quest = _owned_quest(request, quest_id)
    if request.method == "POST":
        form = QuestForm(request.POST, instance=quest, user=request.user)
        if form.is_valid():
            quest = form.save()
            links = sync_quest_exercises(quest, request.POST)
            if quest.is_workout and not links:
                messages.error(
                    request,
                    "Pick at least one exercise for a workout quest.",
                )
            else:
                return redirect("quest_detail", quest_id=quest.id)
    else:
        form = QuestForm(instance=quest, user=request.user)

    existing_links = {item.exercise_id: item for item in quest.workout_items()}
    selected_ids = [str(exercise_id) for exercise_id in existing_links]
    if request.method == "POST":
        selected_ids = request.POST.getlist("exercise_ids")
    return render(
        request,
        "quests/edit_quest.html",
        {
            "form": form,
            "quest": quest,
            "exercise_rows": _exercise_form_rows(
                selected_ids=selected_ids,
                existing_links=existing_links,
                post_data=request.POST if request.method == "POST" else None,
            ),
        },
    )


@require_feature(FEATURE_TODAY)
def exercise_card(request, quest_id, item_id):
    """System-window card for one exercise on a workout quest."""

    quest = _owned_quest(request, quest_id)
    item = get_object_or_404(
        QuestExercise,
        id=item_id,
        quest=quest,
    )
    return render(
        request,
        "quests/exercise_card.html",
        {"quest": quest, "item": item, "exercise": item.exercise},
    )


@require_feature(FEATURE_TODAY)
def toggle_quest_exercise(request, quest_id, item_id):
    """Tick or untick one exercise on a workout quest."""

    if request.method != "POST":
        return redirect("quest_detail", quest_id=quest_id)

    quest = _owned_quest(request, quest_id)
    item = get_object_or_404(QuestExercise, id=item_id, quest=quest)
    item.is_done = not item.is_done
    item.save(update_fields=["is_done"])
    next_page = request.POST.get("next") or ""
    if next_page == "card":
        return redirect("exercise_card", quest_id=quest.id, item_id=item.id)
    return redirect("quest_detail", quest_id=quest.id)


@require_feature(FEATURE_TODAY)
def toggle_exercise_pain(request, quest_id, item_id):
    """Tick or clear the pain flag on one workout exercise.

    Pain, numbness, or tingling means stop. This never opens the
    Penalty Zone and never awards or removes XP.
    """

    if request.method != "POST":
        return redirect("quest_detail", quest_id=quest_id)

    quest = _owned_quest(request, quest_id)
    item = get_object_or_404(QuestExercise, id=item_id, quest=quest)
    flagged = toggle_pain_flag(item)
    if flagged:
        messages.info(
            request,
            "Pain, numbness, or tingling means stop. Skip that movement. No penalty.",
        )
    return redirect("quest_detail", quest_id=quest.id)


@require_feature(FEATURE_TODAY)
def accept_one_more_set(request, quest_id):
    """Accept the optional One More set on a chosen exercise."""

    if request.method != "POST":
        return redirect("quest_detail", quest_id=quest_id)

    quest = _owned_quest(request, quest_id)
    row = accept_one_more(quest, request.POST.get("item_id"))
    if row is None:
        messages.error(request, "One More is not open for that exercise.")
    return redirect("quest_detail", quest_id=quest.id)


@require_feature(FEATURE_TODAY)
def decline_one_more_set(request, quest_id):
    """Decline One More. No XP change and no penalty."""

    if request.method != "POST":
        return redirect("quest_detail", quest_id=quest_id)

    quest = _owned_quest(request, quest_id)
    decline_one_more(quest)
    return redirect("quest_detail", quest_id=quest.id)


@require_feature(FEATURE_TODAY)
def complete_one_more_set(request, quest_id):
    """Mark the extra One More set done and award +10 XP once."""

    if request.method != "POST":
        return redirect("quest_detail", quest_id=quest_id)

    quest = _owned_quest(request, quest_id)
    row = mark_one_more_done(quest, request.user)
    if row is None:
        messages.error(request, "No One More set is waiting on this workout.")
    elif row.xp_awarded:
        messages.success(request, "One More recorded. +10 XP.")
    return redirect("quest_detail", quest_id=quest.id)


@require_feature(FEATURE_TODAY)
def start_mobility_session(request):
    """Create today's quick Mobility flow rest-day workout."""

    if request.method != "POST":
        return redirect("today_schedule")

    quest = create_mobility_session(request.user)
    return redirect("quest_detail", quest_id=quest.id)
