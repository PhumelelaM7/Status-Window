"""Tests for the exercise library, workout quests, and training stakes."""

from datetime import date, datetime, time, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from goals.models import Goal
from quests.models import DaySchedule, Exercise, Quest, QuestExercise
from quests.workouts import (
    EXERCISE_SEED,
    NO_TRAINING_PROMPT,
    REST_DAY_PROMPT,
    compute_workout_streak,
    create_mobility_session,
    workout_streak_for,
)
from sensei.models import MorningBriefing, RestrictionState
from sensei.services import get_active_restriction
from sensei.thoth import collect_goal_stats, fallback_verdict
from sensei.unlocks import grant_full_unlock


SAST = ZoneInfo("Africa/Johannesburg")


def _aware(year, month, day, hour, minute=0):
    """Aware datetime in Africa/Johannesburg."""

    return datetime(year, month, day, hour, minute, tzinfo=SAST)


def _start_day(user, day=None):
    """Mark a local day as started so Today shows the live board."""

    day = day or timezone.localdate()
    schedule, _created = DaySchedule.objects.get_or_create(
        user=user,
        date=day,
        defaults={"start_time": time(9, 0), "day_started": True},
    )
    if not schedule.day_started:
        schedule.day_started = True
        schedule.start_time = time(9, 0)
        schedule.save(update_fields=["day_started", "start_time"])
    return schedule


def _workout(user, title="Morning training", day=None, exercises=None, completed=False):
    """Create a workout quest and link library exercises in order."""

    day = day or timezone.localdate()
    quest = Quest.objects.create(
        user=user,
        title=title,
        scheduled_date=day,
        category=Quest.FLEXIBLE,
        duration_minutes=30,
        is_workout=True,
        is_completed=completed,
        completed_at=timezone.now() if completed else None,
    )
    for index, exercise in enumerate(exercises or []):
        QuestExercise.objects.create(
            quest=quest,
            exercise=exercise,
            order=index,
            sets=exercise.default_sets,
            reps=exercise.default_reps,
            seconds=exercise.default_seconds,
            is_done=completed,
        )
    return quest


@override_settings(TIME_ZONE="Africa/Johannesburg")
class ExerciseSeedTests(TestCase):
    """The data migration seeds the 12-move library."""

    def test_seed_creates_twelve_named_exercises(self):
        names = list(Exercise.objects.order_by("name").values_list("name", flat=True))
        self.assertEqual(Exercise.objects.count(), 12)
        self.assertEqual(
            set(names),
            {row["name"] for row in EXERCISE_SEED},
        )
        push_up = Exercise.objects.get(slug="push-up")
        self.assertEqual(push_up.image_path, "img/exercises/push-up.jpg")
        self.assertTrue(push_up.has_image)
        self.assertEqual(push_up.category, Exercise.PUSH)
        mobility = Exercise.objects.get(slug="mobility-flow")
        self.assertEqual(mobility.default_seconds, 300)
        self.assertFalse(mobility.image_path)
        self.assertFalse(mobility.has_image)
        for exercise in Exercise.objects.all():
            self.assertGreaterEqual(len(exercise.form_tip_list), 2)
            self.assertLessEqual(len(exercise.form_tip_list), 3)


@override_settings(GROQ_API_KEY="", TIME_ZONE="Africa/Johannesburg")
class WorkoutQuestFlowTests(TestCase):
    """Workout quests stay Essential and complete only after every exercise."""

    def setUp(self):
        self.user = User.objects.create_user("trainer", password="test-pass-123")
        grant_full_unlock(self.user)
        self.client.login(username="trainer", password="test-pass-123")
        _start_day(self.user)
        self.push_up = Exercise.objects.get(slug="push-up")
        self.squat = Exercise.objects.get(slug="squat")

    def test_workout_save_forces_essential(self):
        quest = _workout(self.user, exercises=[self.push_up])
        quest.refresh_from_db()
        self.assertEqual(quest.category, Quest.ESSENTIAL)

    def test_add_form_creates_ordered_workout_rows(self):
        response = self.client.post(
            reverse("add_quest"),
            {
                "title": "Push day",
                "goal": "",
                "category": Quest.OPTIONAL,
                "scheduled_date": timezone.localdate().isoformat(),
                "start_time": "09:30",
                "duration_minutes": "30",
                "notes": "",
                "is_workout": "on",
                "exercise_ids": [str(self.push_up.id), str(self.squat.id)],
                f"sets_{self.push_up.id}": "4",
                f"reps_{self.push_up.id}": "8",
                f"sets_{self.squat.id}": "3",
                f"reps_{self.squat.id}": "12",
            },
        )
        self.assertRedirects(response, reverse("today_schedule"))
        quest = Quest.objects.get(user=self.user, title="Push day")
        self.assertTrue(quest.is_workout)
        self.assertEqual(quest.category, Quest.ESSENTIAL)
        rows = list(quest.workout_items())
        self.assertEqual([row.exercise.slug for row in rows], ["push-up", "squat"])
        self.assertEqual(rows[0].sets, 4)
        self.assertEqual(rows[0].reps, 8)

    def test_completion_gate_blocks_until_every_exercise_is_done(self):
        quest = _workout(self.user, exercises=[self.push_up, self.squat])
        blocked = self.client.post(
            reverse("toggle_quest_complete", args=[quest.id]),
            follow=True,
        )
        quest.refresh_from_db()
        self.assertFalse(quest.is_completed)
        self.assertContains(blocked, "Tick every exercise before completing this workout.")
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.points, 0)

        first = quest.workout_items()[0]
        self.client.post(reverse("toggle_quest_exercise", args=[quest.id, first.id]))
        still_blocked = self.client.post(reverse("toggle_quest_complete", args=[quest.id]))
        quest.refresh_from_db()
        self.assertFalse(quest.is_completed)
        self.assertEqual(still_blocked.status_code, 302)

        for item in quest.workout_items():
            if not item.is_done:
                self.client.post(
                    reverse("toggle_quest_exercise", args=[quest.id, item.id])
                )
        afternoon = timezone.make_aware(
            datetime.combine(timezone.localdate(), time(13, 0)),
            timezone.get_current_timezone(),
        )
        with patch("django.utils.timezone.now", return_value=afternoon):
            done = self.client.post(reverse("toggle_quest_complete", args=[quest.id]))
        quest.refresh_from_db()
        self.assertTrue(quest.is_completed)
        self.assertRedirects(
            done,
            reverse(
                "today_schedule_dated",
                args=[
                    quest.scheduled_date.year,
                    quest.scheduled_date.month,
                    quest.scheduled_date.day,
                ],
            ),
        )
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.points, 10)
        self.assertEqual(self.user.profile.xp, 10)

    def test_detail_and_placeholder_card_render(self):
        quest = _workout(self.user, title="Leg day", exercises=[self.squat])
        item = quest.workout_items()[0]
        detail = self.client.get(reverse("quest_detail", args=[quest.id]))
        self.assertContains(detail, "Squat")
        self.assertContains(detail, "quads, glutes")
        self.assertContains(detail, "exercise-placeholder")
        card = self.client.get(reverse("exercise_card", args=[quest.id, item.id]))
        self.assertContains(card, "[ EXERCISE ]")
        self.assertContains(card, "exercise-card-placeholder")
        self.assertContains(card, "Squat")
        self.assertContains(card, "[ DONE ]")
        self.assertContains(card, "[ BACK ]")
        self.assertContains(card, "Sit the hips back and down, chest tall.")

    def test_push_up_card_uses_graphic_without_duplicate_large_title(self):
        quest = _workout(self.user, exercises=[self.push_up])
        item = quest.workout_items()[0]
        card = self.client.get(reverse("exercise_card", args=[quest.id, item.id]))
        self.assertContains(card, "img/exercises/push-up.jpg")
        self.assertContains(card, "exercise-card-kicker")
        self.assertNotContains(card, 'class="exercise-card-name"')
        self.assertContains(card, "chest, triceps, shoulders")


@override_settings(TIME_ZONE="Africa/Johannesburg")
class WorkoutStreakTests(TestCase):
    """Workout streak counts consecutive local training days across midnight SAST."""

    def setUp(self):
        self.user = User.objects.create_user("streaker", password="test-pass-123")
        grant_full_unlock(self.user)
        self.client.login(username="streaker", password="test-pass-123")
        self.push_up = Exercise.objects.get(slug="push-up")

    def test_streak_counts_back_from_yesterday_if_today_is_open(self):
        today = date(2026, 3, 12)
        dates = {date(2026, 3, 10), date(2026, 3, 11)}
        self.assertEqual(compute_workout_streak(dates, today), 2)
        dates.add(today)
        self.assertEqual(compute_workout_streak(dates, today), 3)
        self.assertEqual(compute_workout_streak({date(2026, 3, 9)}, today), 0)

    def test_streak_across_days_and_midnight_sast(self):
        before = _aware(2026, 3, 10, 23, 50)
        after = _aware(2026, 3, 11, 0, 5)
        with patch("django.utils.timezone.now", return_value=before):
            _workout(
                self.user,
                title="Night session",
                day=date(2026, 3, 10),
                exercises=[self.push_up],
                completed=True,
            )
            self.assertEqual(workout_streak_for(self.user), 1)
            status = self.client.get(reverse("profile"))
            self.assertContains(status, "TRAINING")
            self.assertContains(status, "×1")

        with patch("django.utils.timezone.now", return_value=after):
            # After midnight the previous local day still holds the streak
            # until a full day is missed.
            self.assertEqual(timezone.localdate(), date(2026, 3, 11))
            self.assertEqual(workout_streak_for(self.user), 1)
            _workout(
                self.user,
                title="Dawn session",
                day=date(2026, 3, 11),
                exercises=[self.push_up],
                completed=True,
            )
            self.assertEqual(workout_streak_for(self.user), 2)


@override_settings(GROQ_API_KEY="", TIME_ZONE="Africa/Johannesburg")
class DailyWorkoutAnchorTests(TestCase):
    """Today prompts when no workout is logged, and Mobility flow fills the gap."""

    def setUp(self):
        self.user = User.objects.create_user("anchor", password="test-pass-123")
        grant_full_unlock(self.user)
        self.client.login(username="anchor", password="test-pass-123")
        _start_day(self.user)
        Quest.objects.create(
            user=self.user,
            title="Read notes",
            scheduled_date=timezone.localdate(),
            category=Quest.FLEXIBLE,
        )

    def test_today_shows_no_training_prompt(self):
        response = self.client.get(reverse("today_schedule"))
        self.assertContains(response, NO_TRAINING_PROMPT)
        self.assertContains(response, "[ ADD WORKOUT ]")
        self.assertContains(response, "[ MOBILITY FLOW ]")

    def test_prompt_hides_once_a_workout_quest_exists(self):
        _workout(
            self.user,
            exercises=[Exercise.objects.get(slug="push-up")],
        )
        response = self.client.get(reverse("today_schedule"))
        self.assertNotContains(response, NO_TRAINING_PROMPT)

    def test_quick_mobility_session_creates_linked_workout(self):
        response = self.client.post(reverse("start_mobility_session"))
        quest = Quest.objects.get(user=self.user, title="Mobility flow")
        self.assertTrue(quest.is_workout)
        self.assertEqual(quest.category, Quest.ESSENTIAL)
        self.assertEqual(quest.scheduled_date, timezone.localdate())
        item = quest.workout_items().get()
        self.assertEqual(item.exercise.slug, "mobility-flow")
        self.assertRedirects(response, reverse("quest_detail", args=[quest.id]))
        today = self.client.get(reverse("today_schedule"))
        self.assertNotContains(today, NO_TRAINING_PROMPT)
        again = self.client.post(reverse("start_mobility_session"))
        self.assertEqual(
            Quest.objects.filter(user=self.user, title="Mobility flow").count(),
            1,
        )
        self.assertRedirects(again, reverse("quest_detail", args=[quest.id]))


@override_settings(GROQ_API_KEY="", TIME_ZONE="Africa/Johannesburg")
class MissedWorkoutPenaltyTests(TestCase):
    """An incomplete workout at day rollover opens the existing Penalty Zone."""

    def setUp(self):
        self.user = User.objects.create_user("penalty", password="test-pass-123")
        grant_full_unlock(self.user)
        self.client.login(username="penalty", password="test-pass-123")
        self.push_up = Exercise.objects.get(slug="push-up")

    def test_missed_workout_opens_penalty_zone_after_midnight_sast(self):
        before = _aware(2026, 3, 10, 23, 50)
        after = _aware(2026, 3, 11, 0, 5)
        with patch("django.utils.timezone.now", return_value=before):
            DaySchedule.objects.create(
                user=self.user,
                date=date(2026, 3, 10),
                start_time=time(9, 0),
                day_started=True,
            )
            quest = _workout(
                self.user,
                title="Missed press",
                day=date(2026, 3, 10),
                exercises=[self.push_up],
            )
            self.assertIsNone(get_active_restriction(self.user))

        with patch("django.utils.timezone.now", return_value=after):
            restriction = get_active_restriction(self.user)
            self.assertIsNotNone(restriction)
            self.assertTrue(restriction.is_active)
            self.assertIn("Missed press", restriction.reason)
            quest.refresh_from_db()
            self.assertTrue(quest.workout_penalty_applied)
            again = get_active_restriction(self.user)
            self.assertEqual(again.id, restriction.id)
            self.assertEqual(
                RestrictionState.objects.filter(user=self.user, is_active=True).count(),
                1,
            )
            page = self.client.get(reverse("today_schedule"))
            self.assertContains(page, "[ PENALTY ZONE ]")

    def test_overnight_workout_is_not_penalized_just_after_midnight(self):
        before = _aware(2026, 3, 10, 23, 10)
        just_after = _aware(2026, 3, 11, 0, 5)
        after_end = _aware(2026, 3, 11, 1, 5)
        with patch("django.utils.timezone.now", return_value=before):
            DaySchedule.objects.create(
                user=self.user,
                date=date(2026, 3, 10),
                start_time=time(23, 0),
                day_started=True,
            )
            quest = Quest.objects.create(
                user=self.user,
                title="Late session",
                scheduled_date=date(2026, 3, 10),
                duration_minutes=120,
                start_time=time(23, 0),
                is_workout=True,
            )
            QuestExercise.objects.create(
                quest=quest,
                exercise=self.push_up,
                sets=3,
                reps=10,
            )

        with patch("django.utils.timezone.now", return_value=just_after):
            self.assertIsNone(get_active_restriction(self.user))
            quest.refresh_from_db()
            self.assertFalse(quest.workout_penalty_applied)

        with patch("django.utils.timezone.now", return_value=after_end):
            restriction = get_active_restriction(self.user)
            self.assertIsNotNone(restriction)
            self.assertIn("Late session", restriction.reason)


@override_settings(GROQ_API_KEY="", TIME_ZONE="Africa/Johannesburg")
class WorkoutBriefingAndThothTests(TestCase):
    """Briefing leads with today's workout; Thoth stats include training counts."""

    def setUp(self):
        self.user = User.objects.create_user("brieftrain", password="test-pass-123")
        grant_full_unlock(self.user)
        self.client.login(username="brieftrain", password="test-pass-123")
        _start_day(self.user)
        self.push_up = Exercise.objects.get(slug="push-up")
        self.squat = Exercise.objects.get(slug="squat")

    def test_briefing_leads_with_todays_workout(self):
        quest = _workout(
            self.user,
            title="Dawn press",
            exercises=[self.push_up, self.squat],
        )
        response = self.client.get(reverse("sensei_hud"))
        self.assertContains(response, "[ SYSTEM ] MORNING BRIEFING")
        self.assertContains(response, "TODAY'S WORKOUT")
        self.assertContains(response, "Dawn press")
        self.assertContains(response, "2 exercises")
        self.assertContains(response, "TRAINING STREAK")
        body = response.content.decode()
        self.assertLess(body.find("TODAY'S WORKOUT"), body.find("TODAY'S QUESTS"))
        self.assertContains(response, "09:00")
        self.assertEqual(quest.workout_exercises.count(), 2)

    def test_briefing_leads_with_no_training_prompt(self):
        Quest.objects.create(
            user=self.user,
            title="Read notes",
            scheduled_date=timezone.localdate(),
        )
        response = self.client.get(reverse("sensei_hud"))
        self.assertContains(response, NO_TRAINING_PROMPT)
        body = response.content.decode()
        self.assertLess(body.find("TODAY'S WORKOUT"), body.find("TODAY'S QUESTS"))

    def test_thoth_stats_count_workouts_kept_and_missed(self):
        goal = Goal.objects.create(
            user=self.user,
            title="Train for 30 days",
            why_it_matters="Build the habit",
            success_definition="Thirty sessions",
        )
        kept = _workout(
            self.user,
            title="Kept session",
            exercises=[self.push_up],
            completed=True,
        )
        kept.goal = goal
        kept.save()
        missed = _workout(
            self.user,
            title="Missed session",
            exercises=[self.squat],
        )
        missed.goal = goal
        missed.save()
        stats = collect_goal_stats(self.user, goal)
        self.assertEqual(stats["workouts_kept"], 1)
        self.assertEqual(stats["workouts_missed"], 1)
        verdict = fallback_verdict(stats)
        self.assertIn("1 workouts kept", verdict)
        self.assertIn("1 workouts missed", verdict)

        period_goal = Goal.objects.create(
            user=self.user,
            title="Unlinked block",
            why_it_matters="Stay consistent",
            success_definition="Show up",
        )
        period_stats = collect_goal_stats(self.user, period_goal)
        self.assertEqual(period_stats["quest_scope"], "period")
        self.assertGreaterEqual(period_stats["workouts_kept"], 1)
        self.assertGreaterEqual(period_stats["workouts_missed"], 1)


@override_settings(GROQ_API_KEY="", TIME_ZONE="Africa/Johannesburg")
class RestDayRuleTests(TestCase):
    """Rest days are free: they skip the streak and do not open Penalty Zone."""

    def setUp(self):
        self.user = User.objects.create_user("rester", password="test-pass-123")
        grant_full_unlock(self.user)
        self.client.login(username="rester", password="test-pass-123")
        self.push_up = Exercise.objects.get(slug="push-up")

    def test_rest_days_skip_without_breaking_or_extending_streak(self):
        # 13 Mar 2026 is Friday, 14th Saturday, 15th Sunday.
        friday = date(2026, 3, 13)
        saturday = date(2026, 3, 14)
        sunday = date(2026, 3, 15)
        self.assertEqual(saturday.weekday(), 5)
        completed = {friday, sunday}
        self.assertEqual(
            compute_workout_streak(completed, sunday, rest_weekdays={5}),
            2,
        )
        self.assertEqual(compute_workout_streak(completed, sunday), 1)
        # A rest day with no workout does not add to the streak.
        self.assertEqual(
            compute_workout_streak({friday}, saturday, rest_weekdays={5}),
            1,
        )
        # Training on a rest day still extends the streak.
        self.assertEqual(
            compute_workout_streak({friday, saturday}, saturday, rest_weekdays={5}),
            2,
        )

    def test_profile_saves_weekly_rest_days(self):
        page = self.client.get(reverse("profile"))
        self.assertContains(page, "WEEKLY REST DAYS")
        self.assertContains(page, "Saturday")
        response = self.client.post(
            reverse("profile"),
            {"save_rest_days": "1", "rest_days": ["5", "6"]},
        )
        self.assertRedirects(response, reverse("profile"))
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.rest_days, [5, 6])

    def test_rest_day_prompt_and_briefing(self):
        today = timezone.localdate()
        self.user.profile.rest_days = [today.weekday()]
        self.user.profile.save(update_fields=["rest_days"])
        _start_day(self.user)
        Quest.objects.create(
            user=self.user,
            title="Read notes",
            scheduled_date=today,
        )
        # Briefing opens on the first page of the local day, so read it
        # before Today consumes the once-per-day window.
        briefing = self.client.get(reverse("sensei_hud"))
        self.assertContains(briefing, "TODAY'S WORKOUT")
        self.assertContains(briefing, "Rest day")
        self.assertNotContains(briefing, NO_TRAINING_PROMPT)
        today_page = self.client.get(reverse("today_schedule"))
        self.assertContains(today_page, REST_DAY_PROMPT)
        self.assertNotContains(today_page, NO_TRAINING_PROMPT)
        self.assertContains(today_page, "[ MOBILITY FLOW ]")

    def test_empty_rest_day_does_not_open_penalty_zone(self):
        saturday = date(2026, 3, 14)
        sunday_morning = _aware(2026, 3, 15, 0, 5)
        self.user.profile.rest_days = [5]
        self.user.profile.save(update_fields=["rest_days"])
        DaySchedule.objects.create(
            user=self.user,
            date=saturday,
            start_time=time(9, 0),
            day_started=True,
        )
        Quest.objects.create(
            user=self.user,
            title="Read notes",
            scheduled_date=saturday,
        )
        with patch("django.utils.timezone.now", return_value=sunday_morning):
            self.assertEqual(timezone.localdate(), date(2026, 3, 15))
            self.assertIsNone(get_active_restriction(self.user))
            self.assertFalse(
                RestrictionState.objects.filter(user=self.user, is_active=True).exists()
            )

    def test_unfinished_workout_on_a_rest_day_opens_penalty_zone(self):
        saturday = date(2026, 3, 14)
        sunday_morning = _aware(2026, 3, 15, 0, 5)
        self.user.profile.rest_days = [5]
        self.user.profile.save(update_fields=["rest_days"])
        with patch(
            "django.utils.timezone.now",
            return_value=_aware(2026, 3, 14, 10, 0),
        ):
            DaySchedule.objects.create(
                user=self.user,
                date=saturday,
                start_time=time(9, 0),
                day_started=True,
            )
            quest = _workout(
                self.user,
                title="Optional Saturday press",
                day=saturday,
                exercises=[self.push_up],
            )
        with patch("django.utils.timezone.now", return_value=sunday_morning):
            restriction = get_active_restriction(self.user)
            self.assertIsNotNone(restriction)
            self.assertTrue(restriction.locks(RestrictionState.FEATURE_RANK_PROGRESS))
            self.assertIn("Optional Saturday press", restriction.reason)
            quest.refresh_from_db()
            self.assertTrue(quest.workout_penalty_applied)
