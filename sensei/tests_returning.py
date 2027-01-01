"""Tests for the deterministic returning-hunter System notice."""

from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from quests.models import DaySchedule, Quest
from sensei.models import RestrictionState
from sensei.returning import (
    away_label,
    build_return_notice,
    days_away,
    mitoshi_return_line,
)
from sensei.unlocks import grant_full_unlock


class ReturnNoticeCopyTests(TestCase):
    """Away labels and Mitoshi lines stay short and deterministic."""

    def test_away_variants(self):
        self.assertEqual(away_label(0), "SAME DAY")
        self.assertEqual(away_label(1), "1 DAY")
        self.assertEqual(away_label(4), "4 DAYS")
        self.assertIn("Same day return", mitoshi_return_line(0, False))
        self.assertIn("short absence", mitoshi_return_line(2, False))
        stern = mitoshi_return_line(3, False)
        self.assertIn("Cultivation needs consistency", stern)
        self.assertIn("Penalty Zone", mitoshi_return_line(5, True))
        for line in (
            mitoshi_return_line(0, False),
            mitoshi_return_line(1, False),
            mitoshi_return_line(3, False),
            mitoshi_return_line(3, True),
        ):
            self.assertNotIn("—", line)
            self.assertNotIn("–", line)


class ReturnNoticeLoginTests(TestCase):
    """The notice appears once after a real returning login."""

    def setUp(self):
        self.user = User.objects.create_user("returner", password="test-pass-123")
        grant_full_unlock(self.user)
        self.user.profile.rank = "D"
        self.user.profile.level = 5
        self.user.profile.save()

    def _login(self):
        return self.client.post(
            reverse("login"),
            {"username": "returner", "password": "test-pass-123"},
            follow=True,
        )

    def _set_last_login(self, when):
        User.objects.filter(pk=self.user.pk).update(last_login=when)
        self.user.refresh_from_db()

    def test_shows_once_after_login_and_not_on_second_view(self):
        now = timezone.localtime()
        earlier_today = now - timedelta(minutes=10)
        if earlier_today.date() != now.date():
            earlier_today = now.replace(hour=0, minute=1, second=0, microsecond=0)
        self._set_last_login(earlier_today)
        first = self._login()
        self.assertContains(first, "[ SYSTEM ] Hunter returner has returned.")
        self.assertContains(first, "RANK D")
        self.assertContains(first, "LV 5")
        self.assertContains(first, "mitoshi-portrait.jpg")
        self.assertContains(first, "[ DISMISS ]")
        self.assertContains(first, "Same day return")

        second = self.client.get(reverse("sensei_hud"))
        self.assertNotContains(second, "has returned.")
        self.assertNotContains(second, "[ DISMISS ]")

    def test_not_shown_after_registration(self):
        response = self.client.post(
            reverse("signup"),
            {
                "username": "brandnew",
                "email": "brandnew@example.com",
                "password1": "Complex-pass-123",
                "password2": "Complex-pass-123",
                "consent": "on",
            },
            follow=True,
        )
        self.assertContains(response, "[ SYSTEM AWAKENING ]")
        self.assertNotContains(response, "has returned.")

    def test_away_one_to_two_days_variant(self):
        self._set_last_login(timezone.now() - timedelta(days=2))
        response = self._login()
        self.assertContains(response, "AWAY 2 DAYS")
        self.assertContains(response, "A short absence, hunter.")

    def test_away_three_plus_days_variant(self):
        self._set_last_login(timezone.now() - timedelta(days=4))
        Quest.objects.create(
            user=self.user,
            title="Open drill",
            scheduled_date=timezone.localdate(),
            category=Quest.FLEXIBLE,
        )
        Quest.objects.create(
            user=self.user,
            title="Kept essential",
            scheduled_date=timezone.localdate(),
            category=Quest.ESSENTIAL,
            is_completed=True,
        )
        DaySchedule.objects.create(
            user=self.user,
            date=timezone.localdate(),
            is_cleared=True,
            day_started=True,
        )
        response = self._login()
        self.assertContains(response, "AWAY 4 DAYS")
        self.assertContains(response, "Cultivation needs consistency")
        self.assertContains(response, "1 quest remains. 1 done.")
        self.assertContains(response, "STREAK ×1")

    def test_penalty_zone_variant(self):
        self._set_last_login(timezone.now() - timedelta(days=1))
        RestrictionState.objects.create(
            user=self.user,
            is_active=True,
            penalty_tier=1,
            locked_features=["rank_progress"],
            reason="Return penalty",
            expires_at=timezone.now() + timedelta(hours=24),
            recovery_quest_title="Recovery Quest: 20-minute focused reset",
        )
        response = self._login()
        self.assertContains(response, "[ SYSTEM ] Hunter returner has returned.")
        self.assertContains(response, "The Penalty Zone is still open, hunter.")
        self.assertNotContains(response, "A short absence, hunter.")

    def test_build_return_notice_uses_previous_login(self):
        previous = timezone.now() - timedelta(days=3)
        self.assertEqual(days_away(previous), 3)
        notice = build_return_notice(self.user, previous)
        self.assertEqual(notice["system_line"], "[ SYSTEM ] Hunter returner has returned.")
        self.assertEqual(notice["days_away"], 3)
        self.assertIn("Cultivation needs consistency", notice["mitoshi_line"])
