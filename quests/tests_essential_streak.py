"""Daily streak now depends on Essential quests, rest days, and pain flags."""

from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from quests.models import DaySchedule, Exercise, Quest, QuestExercise
from quests.scheduling import (
    essential_streak_for,
    streak_reset_line,
)
from quests.tests_workouts import _start_day, _workout
from sensei.models import RestrictionState
from sensei.services import get_active_restriction
from sensei.unlocks import grant_full_unlock
from quests.workouts import apply_missed_workout_penalties, workout_streak_for


def _essential(user, day, title="Must do", completed=False, **kwargs):
    """Create one enabled Essential quest on `day`."""

    fields = {
        "user": user,
        "title": title,
        "scheduled_date": day,
        "category": Quest.ESSENTIAL,
        "is_completed": completed,
        "completed_at": timezone.now() if completed else None,
    }
    fields.update(kwargs)
    return Quest.objects.create(**fields)


@override_settings(GROQ_API_KEY="", TIME_ZONE="Africa/Johannesburg")
class EssentialStreakTests(TestCase):
    """The day streak counts Essential completion, not a cleared board."""

    def setUp(self):
        self.user = User.objects.create_user("essential", password="test-pass-123")
        grant_full_unlock(self.user)
        self.client.login(username="essential", password="test-pass-123")
        self.today = timezone.localdate()
        _start_day(self.user, self.today)

    def test_streak_holds_when_all_essentials_are_done(self):
        yesterday = self.today - timedelta(days=1)
        two_ago = self.today - timedelta(days=2)
        _essential(self.user, two_ago, completed=True)
        _essential(self.user, yesterday, completed=True)
        _essential(self.user, self.today, completed=True)
        Quest.objects.create(
            user=self.user,
            title="Optional reading",
            scheduled_date=yesterday,
            category=Quest.FLEXIBLE,
            is_completed=False,
        )
        self.assertEqual(essential_streak_for(self.user, self.today), 3)
        self.assertEqual(streak_reset_line(self.user, self.today), "")

    def test_streak_breaks_when_one_essential_is_missed(self):
        yesterday = self.today - timedelta(days=1)
        two_ago = self.today - timedelta(days=2)
        _essential(self.user, two_ago, completed=True)
        _essential(self.user, yesterday, title="Kept", completed=True)
        _essential(self.user, yesterday, title="Missed", completed=False)
        self.assertEqual(essential_streak_for(self.user, self.today), 0)
        self.assertEqual(
            streak_reset_line(self.user, self.today),
            "[ SYSTEM ] Streak reset: 1 Essential quest left unfinished yesterday.",
        )

    def test_rest_day_holds_the_streak(self):
        yesterday = self.today - timedelta(days=1)
        two_ago = self.today - timedelta(days=2)
        self.user.profile.rest_days = [yesterday.weekday()]
        self.user.profile.save(update_fields=["rest_days"])
        _essential(self.user, two_ago, completed=True)
        _essential(self.user, yesterday, completed=False)
        _essential(self.user, self.today, completed=True)
        self.assertEqual(essential_streak_for(self.user, self.today), 2)
        self.assertEqual(streak_reset_line(self.user, self.today), "")

    def test_day_with_no_essentials_holds_the_streak(self):
        yesterday = self.today - timedelta(days=1)
        two_ago = self.today - timedelta(days=2)
        _essential(self.user, two_ago, completed=True)
        Quest.objects.create(
            user=self.user,
            title="Flexible only",
            scheduled_date=yesterday,
            category=Quest.FLEXIBLE,
            is_completed=False,
        )
        _essential(self.user, self.today, completed=True)
        self.assertEqual(essential_streak_for(self.user, self.today), 2)
        self.assertEqual(streak_reset_line(self.user, self.today), "")

    def test_pain_flagged_workout_counts_as_done(self):
        yesterday = self.today - timedelta(days=1)
        push_up = Exercise.objects.get(slug="push-up")
        squat = Exercise.objects.get(slug="squat")
        workout = _workout(
            self.user,
            title="Pain session",
            day=yesterday,
            exercises=[push_up, squat],
        )
        items = list(workout.workout_items())
        items[0].is_done = True
        items[0].save(update_fields=["is_done"])
        items[1].pain_flagged = True
        items[1].save(update_fields=["pain_flagged"])
        self.assertFalse(workout.is_completed)
        self.assertEqual(essential_streak_for(self.user, self.today), 1)
        self.assertEqual(streak_reset_line(self.user, self.today), "")

    def test_missed_workout_still_opens_penalty_zone(self):
        yesterday = self.today - timedelta(days=1)
        push_up = Exercise.objects.get(slug="push-up")
        _workout(
            self.user,
            title="Missed session",
            day=yesterday,
            exercises=[push_up],
        )
        apply_missed_workout_penalties(self.user, today=self.today)
        self.assertIsNotNone(get_active_restriction(self.user))
        self.assertTrue(
            RestrictionState.objects.filter(user=self.user, is_active=True).exists()
        )

    def test_training_streak_keeps_rest_day_skip_logic(self):
        yesterday = self.today - timedelta(days=1)
        two_ago = self.today - timedelta(days=2)
        self.user.profile.rest_days = [yesterday.weekday()]
        self.user.profile.save(update_fields=["rest_days"])
        push_up = Exercise.objects.get(slug="push-up")
        _workout(
            self.user,
            day=two_ago,
            exercises=[push_up],
            completed=True,
        )
        self.assertEqual(workout_streak_for(self.user, self.today), 1)

    def test_today_header_uses_day_labels_and_shows_reset_reason(self):
        yesterday = self.today - timedelta(days=1)
        _essential(self.user, yesterday, completed=False)
        response = self.client.get(reverse("today_schedule"))
        self.assertContains(response, "STREAK 0 days")
        self.assertContains(response, "TRAIN 0 days")
        self.assertNotContains(response, "STREAK ×0")
        self.assertNotContains(response, "TRAIN ×0")
        self.assertContains(
            response,
            "[ SYSTEM ] Streak reset: 1 Essential quest left unfinished yesterday.",
        )
