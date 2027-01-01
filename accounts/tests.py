"""Tests for the Status profile page and real computed stats."""

from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from goals.models import Goal
from quests.models import DaySchedule, Quest
from sensei.unlocks import grant_full_unlock


class ProfileStatusTests(TestCase):
    """Profile numbers come from Quest, Goal, DaySchedule, and Profile."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="MostOddUser",
            password="test-pass-123",
        )
        self.other = User.objects.create_user(
            username="other",
            password="test-pass-123",
        )
        self.client.login(username="MostOddUser", password="test-pass-123")
        grant_full_unlock(self.user)

    def test_profile_requires_login(self):
        self.client.logout()
        response = self.client.get(reverse("profile"))
        self.assertRedirects(response, "/sensei/welcome/?next=/accounts/profile/")

    def test_profile_shows_real_stats_not_sample_numbers(self):
        today = timezone.localdate()
        self.user.profile.display_name = "MostOddUser"
        self.user.profile.points = 320
        self.user.profile.save()

        Quest.objects.create(
            user=self.user,
            title="Done quest",
            scheduled_date=today,
            is_completed=True,
        )
        Quest.objects.create(
            user=self.user,
            title="Open quest",
            scheduled_date=today,
            category=Quest.FLEXIBLE,
            is_completed=False,
        )
        # Another account's completed quest must not inflate the count.
        Quest.objects.create(
            user=self.other,
            title="Their quest",
            scheduled_date=today,
            is_completed=True,
        )

        Goal.objects.create(
            user=self.user,
            title="Frontline prep",
            why_it_matters="Need it",
            success_definition="Ready",
            term=Goal.SHORT_TERM,
            is_completed=True,
            is_active=False,
        )
        Goal.objects.create(
            user=self.user,
            title="Workout routine",
            why_it_matters="Health",
            success_definition="Consistent",
            term=Goal.LONG_TERM,
            end_date=today + timedelta(days=120),
            is_active=True,
        )

        DaySchedule.objects.create(
            user=self.user, date=today, is_cleared=True, day_started=True
        )
        DaySchedule.objects.create(
            user=self.user,
            date=today - timedelta(days=1),
            is_cleared=True,
            day_started=True,
        )
        Quest.objects.create(
            user=self.user,
            title="Yesterday essential",
            scheduled_date=today - timedelta(days=1),
            category=Quest.ESSENTIAL,
            is_completed=True,
        )
        DaySchedule.objects.create(
            user=self.other, date=today, is_cleared=True, day_started=True
        )

        response = self.client.get(reverse("profile"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "[ STATUS ]")
        self.assertContains(response, "+10 per quest completed · +50 per goal completed")
        self.assertContains(response, "320")
        self.assertEqual(response.context["quests_completed"], 2)
        self.assertEqual(response.context["goals_completed"], 1)
        self.assertEqual(response.context["days_cleared"], 2)
        self.assertEqual(response.context["streak"], 2)
        self.assertEqual(response.context["highest_streak"], 2)
        self.assertContains(response, "Workout routine")
        self.assertContains(response, "LONG")
        self.assertNotContains(response, "Frontline prep")
        # Status now shows the real hunter ladder stored on Profile.
        self.assertContains(response, "RANK")
        self.assertContains(response, "LEVEL")
        self.assertContains(response, "XP")
        self.assertEqual(response.context["profile"].rank, "E")
        self.assertEqual(response.context["profile"].level, 1)
        self.assertEqual(response.context["profile"].xp, 0)

    def test_save_display_name_updates_profile_only(self):
        response = self.client.post(
            reverse("profile"),
            {"display_name": "Hunter"},
        )
        self.assertRedirects(response, reverse("profile"))
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.display_name, "Hunter")
        self.user.refresh_from_db()
        self.assertEqual(self.user.username, "MostOddUser")

        page = self.client.get(reverse("profile"))
        self.assertContains(page, "Hunter")
