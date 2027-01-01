"""Tests for The Reckoning weekly reflection."""

from datetime import date, datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from sensei.models import WeeklyReckoning
from sensei.reckoning import FALLBACK_DIRECT, FALLBACK_HONEST, QUESTIONS
from sensei.unlocks import grant_full_unlock


SAST = ZoneInfo("Africa/Johannesburg")

LONG_A = "I delayed the morning session and called it planning."
LONG_B = "I left the squat work sitting while I scrolled instead."
LONG_C = "Next week I will start the workout before I open my phone."
HONEST_A = "I missed Tuesday training and made a thin excuse for it."
HONEST_B = "I skipped the evening quest I knew I should have done."
HONEST_C = "Next week I will write the miss down and train anyway."


def _aware(year, month, day, hour=9, minute=0):
    """Aware datetime in Africa/Johannesburg."""

    return datetime(year, month, day, hour, minute, tzinfo=SAST)


@override_settings(GROQ_API_KEY="", TIME_ZONE="Africa/Johannesburg")
class WeeklyReckoningTests(TestCase):
    """Sunday card, once-per-week XP, honest misses, and the fallback reply."""

    def setUp(self):
        self.user = User.objects.create_user("reckon", password="test-pass-123")
        grant_full_unlock(self.user)
        self.client.login(username="reckon", password="test-pass-123")

    def _answer_all(self, answers):
        for text in answers:
            self.client.post(reverse("sensei_reckoning_answer"), {"answer": text})

    def test_sunday_card_shows_one_question_at_a_time(self):
        sunday = _aware(2026, 3, 15, 10, 0)
        with patch("django.utils.timezone.now", return_value=sunday):
            page = self.client.get(reverse("sensei_hud"))
            self.assertContains(page, "[ THE RECKONING 1 / 3 ]")
            self.assertContains(page, QUESTIONS[0])
            self.assertNotContains(page, QUESTIONS[1])
            self.client.post(
                reverse("sensei_reckoning_answer"),
                {"answer": LONG_A},
            )
            second = self.client.get(reverse("sensei_hud"))
            self.assertContains(second, "[ THE RECKONING 2 / 3 ]")
            self.assertContains(second, QUESTIONS[1])

    def test_reckoning_xp_once_per_week_even_on_honest_misses(self):
        sunday = _aware(2026, 3, 15, 11, 0)
        with patch("django.utils.timezone.now", return_value=sunday):
            self._answer_all([HONEST_A, HONEST_B, HONEST_C])
            submit = self.client.post(reverse("sensei_reckoning_submit"), follow=True)
            self.assertContains(submit, FALLBACK_HONEST)
            self.user.profile.refresh_from_db()
            self.assertEqual(self.user.profile.xp, 15)
            row = WeeklyReckoning.objects.get(user=self.user)
            self.assertTrue(row.honesty_acknowledged)
            self.assertEqual(row.xp_awarded, 15)
            self.assertTrue(row.used_fallback)
            again = self.client.post(reverse("sensei_reckoning_submit"), follow=True)
            self.user.profile.refresh_from_db()
            self.assertEqual(self.user.profile.xp, 15)
            self.assertEqual(WeeklyReckoning.objects.filter(user=self.user).count(), 1)
            self.assertContains(again, "[ PAST RECKONINGS ]")

    def test_fallback_reply_without_groq(self):
        sunday = _aware(2026, 3, 15, 18, 0)
        with patch("django.utils.timezone.now", return_value=sunday):
            self._answer_all([LONG_A, LONG_B, LONG_C])
            self.client.post(reverse("sensei_reckoning_submit"))
            row = WeeklyReckoning.objects.get(user=self.user)
            self.assertTrue(row.used_fallback)
            self.assertEqual(row.mitoshi_reply, FALLBACK_DIRECT)
            self.assertEqual(row.week_start, date(2026, 3, 15))
