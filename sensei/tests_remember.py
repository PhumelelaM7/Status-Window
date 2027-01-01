"""Tests for the Remember the Fire briefing line."""

from datetime import date, datetime, time, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from goals.models import Goal, GoalCompletionReport
from quests.models import DaySchedule, Exercise, Quest, QuestExercise
from sensei.briefing import build_briefing_payload, remember_the_fire_needed
from sensei.models import MorningBriefing, RestrictionState
from sensei.unlocks import grant_full_unlock


SAST = ZoneInfo("Africa/Johannesburg")
PROOF_TEXT = (
    "I finished the river loop in 32 minutes and logged every split. "
    "The success definition was to finish without walking, and I did."
)


def _aware(year, month, day, hour=8, minute=0):
    """Aware datetime in Africa/Johannesburg."""

    return datetime(year, month, day, hour, minute, tzinfo=SAST)


def _workout(user, day, completed=False, title="Training"):
    """Create a workout quest with one push-up row."""

    quest = Quest.objects.create(
        user=user,
        title=title,
        scheduled_date=day,
        duration_minutes=30,
        is_workout=True,
        is_completed=completed,
        completed_at=timezone.now() if completed else None,
    )
    exercise = Exercise.objects.get(slug="push-up")
    QuestExercise.objects.create(
        quest=quest,
        exercise=exercise,
        sets=3,
        reps=10,
        is_done=completed,
    )
    return quest


@override_settings(GROQ_API_KEY="", TIME_ZONE="Africa/Johannesburg")
class RememberTheFireTests(TestCase):
    """REMEMBER appears only under the named conditions, with a no-proof fallback."""

    def setUp(self):
        self.user = User.objects.create_user("fire", password="test-pass-123")
        grant_full_unlock(self.user)
        self.client.login(username="fire", password="test-pass-123")
        self.today = date(2026, 3, 12)
        DaySchedule.objects.create(
            user=self.user,
            date=self.today,
            start_time=time(9, 0),
            day_started=True,
        )

    def _payload(self, when):
        with patch("django.utils.timezone.now", return_value=when):
            return build_briefing_payload(self.user, today=when.date(), now=when)

    def test_no_remember_on_a_clean_morning(self):
        when = _aware(2026, 3, 12)
        payload = self._payload(when)
        self.assertIsNone(payload["remember"])
        self.assertFalse(remember_the_fire_needed(self.user, self.today))

    def test_remember_after_missed_workout_uses_proof(self):
        _workout(self.user, date(2026, 3, 11), completed=False, title="Missed press")
        goal = Goal.objects.create(
            user=self.user,
            title="River 5K",
            why_it_matters="Build the habit",
            success_definition="Finish without walking",
            is_completed=True,
        )
        GoalCompletionReport.objects.create(
            user=self.user,
            goal=goal,
            text=PROOF_TEXT,
            proof_url="https://example.com/proof",
            verdict=GoalCompletionReport.VERDICT_PASS,
        )
        when = _aware(2026, 3, 12)
        payload = self._payload(when)
        self.assertIsNotNone(payload["remember"])
        self.assertEqual(payload["remember"]["kicker"], "REMEMBER")
        self.assertIn("You have done hard things before.", payload["remember"]["line"])
        self.assertIn("River 5K", payload["remember"]["line"])
        self.assertTrue(payload["remember"]["used_proof"])
        self.assertLessEqual(len(payload["remember"]["snippet"]), 100)
        MorningBriefing.objects.filter(user=self.user).delete()
        with patch("django.utils.timezone.now", return_value=when):
            page = self.client.get(reverse("sensei_hud"))
        self.assertContains(page, "REMEMBER")
        self.assertContains(page, "You have done hard things before.")

    def test_remember_when_penalty_zone_is_active(self):
        RestrictionState.objects.create(
            user=self.user,
            is_active=True,
            penalty_tier=1,
            locked_features=["rank_progress"],
            reason="Briefing fire",
            expires_at=timezone.now() + timedelta(hours=12),
            recovery_quest_title="Recovery Quest: 20-minute focused reset",
        )
        payload = self._payload(_aware(2026, 3, 12))
        self.assertIsNotNone(payload["remember"])

    def test_remember_when_streak_falls_to_zero_after_three(self):
        for offset in (6, 5, 4):
            _workout(
                self.user,
                self.today - timedelta(days=offset),
                completed=True,
                title=f"Kept {offset}",
            )
        payload = self._payload(_aware(2026, 3, 12))
        self.assertEqual(payload["training_streak"], 0)
        self.assertIsNotNone(payload["remember"])

    def test_no_proof_falls_back_to_completed_workout_count(self):
        _workout(self.user, date(2026, 3, 11), completed=False, title="Missed press")
        _workout(self.user, date(2026, 3, 8), completed=True, title="Old press")
        payload = self._payload(_aware(2026, 3, 12))
        self.assertIsNotNone(payload["remember"])
        self.assertFalse(payload["remember"]["used_proof"])
        self.assertIn("completed workout", payload["remember"]["line"])
        self.assertIn("You have done hard things before.", payload["remember"]["line"])
