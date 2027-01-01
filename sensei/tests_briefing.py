"""Tests for Mitoshi's once-per-day morning briefing."""

import json
from datetime import date, datetime, time, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from quests.models import DaySchedule, Quest
from sensei.briefing import FALLBACK_FOCUS, greeting_for_hour, streak_days_label
from sensei.models import MorningBriefing, RestrictionState, SenseiMessage
from sensei.unlocks import grant_full_unlock


SAST = ZoneInfo("Africa/Johannesburg")


def _aware(year, month, day, hour, minute=0):
    """Aware datetime in Africa/Johannesburg."""

    return datetime(year, month, day, hour, minute, tzinfo=SAST)


@override_settings(GROQ_API_KEY="", TIME_ZONE="Africa/Johannesburg")
class MorningBriefingViewTests(TestCase):
    """The briefing window opens once per local day for unlocked hunters."""

    def setUp(self):
        self.user = User.objects.create_user("briefhunter", password="test-pass-123")
        grant_full_unlock(self.user)
        self.client.login(username="briefhunter", password="test-pass-123")
        today = timezone.localdate()
        DaySchedule.objects.create(
            user=self.user,
            date=today,
            start_time=time(9, 0),
            day_started=True,
        )
        Quest.objects.create(
            user=self.user,
            title="Dawn drill",
            scheduled_date=today,
            category=Quest.ESSENTIAL,
            duration_minutes=30,
            order=0,
        )
        Quest.objects.create(
            user=self.user,
            title="Read notes",
            scheduled_date=today,
            category=Quest.FLEXIBLE,
            duration_minutes=20,
            order=0,
        )
        Quest.objects.create(
            user=self.user,
            title="Stretch",
            scheduled_date=today,
            category=Quest.OPTIONAL,
            duration_minutes=10,
            order=0,
        )
        Quest.objects.create(
            user=self.user,
            title="Later review",
            scheduled_date=today,
            category=Quest.ESSENTIAL,
            duration_minutes=15,
            order=1,
        )

    def test_shows_once_on_first_load_of_the_day(self):
        response = self.client.get(reverse("sensei_hud"))
        self.assertContains(response, "[ SYSTEM ] MORNING BRIEFING")
        self.assertContains(response, "id=\"morning-briefing\"")
        self.assertContains(response, "system-boot")
        self.assertContains(response, "data-typewriter")
        self.assertContains(response, "Begin")
        self.assertContains(response, "briefing-close")
        self.assertContains(response, "4 quests today: 2 essential, 1 flexible, 1 optional.")
        self.assertContains(response, "Dawn drill")
        self.assertContains(response, "09:00")
        self.assertContains(response, "STREAK")
        self.assertContains(response, "0 days")
        self.assertNotContains(response, "STREAK ×0")
        self.assertContains(response, FALLBACK_FOCUS)
        self.assertNotContains(response, "Player")
        row = MorningBriefing.objects.get(user=self.user, date=timezone.localdate())
        self.assertTrue(row.briefing_seen)
        self.assertTrue(row.focus_line)

    def test_does_not_show_twice_on_the_same_day(self):
        first = self.client.get(reverse("sensei_hud"))
        self.assertContains(first, "[ SYSTEM ] MORNING BRIEFING")
        second = self.client.get(reverse("sensei_hud"))
        self.assertNotContains(second, "[ SYSTEM ] MORNING BRIEFING")
        self.assertNotContains(second, "id=\"morning-briefing\"")
        self.assertEqual(
            MorningBriefing.objects.filter(user=self.user).count(),
            1,
        )

    def test_empty_quests_link_to_add(self):
        Quest.objects.filter(user=self.user).delete()
        response = self.client.get(reverse("sensei_hud"))
        self.assertContains(response, "No quests are set for today.")
        self.assertContains(response, "[ ADD QUESTS ]")
        self.assertContains(response, reverse("add_quest"))

    def test_penalty_zone_status_when_xp_frozen(self):
        RestrictionState.objects.create(
            user=self.user,
            is_active=True,
            penalty_tier=1,
            locked_features=["rank_progress"],
            reason="Briefing penalty",
            expires_at=timezone.now() + timedelta(hours=12),
            recovery_quest_title="Recovery Quest: 20-minute focused reset",
        )
        response = self.client.get(reverse("sensei_hud"))
        self.assertContains(response, "Penalty Zone open. XP is frozen.")
        self.assertContains(response, "Recovery Quest: 20-minute focused reset")

    def test_merges_welcome_back_instead_of_stacking(self):
        self.client.logout()
        earlier = timezone.now() - timedelta(days=2)
        User.objects.filter(pk=self.user.pk).update(last_login=earlier)
        response = self.client.post(
            reverse("login"),
            {"username": "briefhunter", "password": "test-pass-123"},
            follow=True,
        )
        self.assertContains(response, "[ SYSTEM ] MORNING BRIEFING")
        self.assertContains(response, "[ SYSTEM ] Hunter briefhunter has returned.")
        self.assertContains(response, "[ DISMISS ]")
        self.assertNotContains(response, 'id="return-notice"')

    def test_logged_out_welcome_has_no_briefing(self):
        self.client.logout()
        response = self.client.get(reverse("sensei_welcome"))
        self.assertNotContains(response, "[ SYSTEM ] MORNING BRIEFING")
        self.assertContains(response, "mitoshi-portrait.jpg")


@override_settings(GROQ_API_KEY="", TIME_ZONE="Africa/Johannesburg")
class MorningBriefingUnlockTests(TestCase):
    """Mitoshi must be open; quests list only after Daily Quests unlock."""

    def setUp(self):
        self.user = User.objects.create_user("lockhunter", password="test-pass-123")
        self.client.login(username="lockhunter", password="test-pass-123")

    def test_fresh_hunter_sees_briefing_without_quest_list(self):
        response = self.client.get(reverse("sensei_hud"))
        self.assertContains(response, "[ SYSTEM ] MORNING BRIEFING")
        self.assertContains(response, "[ SYSTEM AWAKENING ]")
        self.assertNotContains(response, "TODAY'S QUESTS")
        self.assertContains(response, reverse("sensei_hud"))

    def test_daily_quests_unlock_lists_todays_quests(self):
        SenseiMessage.objects.create(
            user=self.user,
            role=SenseiMessage.ROLE_USER,
            content="I am ready.",
        )
        Quest.objects.create(
            user=self.user,
            title="First quest",
            scheduled_date=timezone.localdate(),
            category=Quest.ESSENTIAL,
        )
        response = self.client.get(reverse("sensei_hud"))
        self.assertContains(response, "TODAY'S QUESTS")
        self.assertContains(response, "First quest")
        self.assertContains(response, reverse("today_schedule"))


@override_settings(TIME_ZONE="Africa/Johannesburg")
class MorningBriefingGroqTests(TestCase):
    """Focus line uses one Groq call per day and falls back offline."""

    def setUp(self):
        self.user = User.objects.create_user("groqhunter", password="test-pass-123")
        grant_full_unlock(self.user)
        self.client.login(username="groqhunter", password="test-pass-123")

    def test_groq_failure_uses_deterministic_fallback(self):
        with override_settings(GROQ_API_KEY="test-key"):
            with patch(
                "sensei.client.call_groq",
                side_effect=RuntimeError("down"),
            ):
                response = self.client.get(reverse("sensei_hud"))
        self.assertContains(response, FALLBACK_FOCUS)
        row = MorningBriefing.objects.get(user=self.user)
        self.assertEqual(row.focus_line, FALLBACK_FOCUS)
        self.assertTrue(row.used_fallback)

    def test_caches_focus_and_calls_groq_only_once_per_day(self):
        payload = json.dumps({
            "focus": "Finish the dawn drill before the day spreads thin, hunter."
        })
        with override_settings(GROQ_API_KEY="test-key"):
            with patch("sensei.client.call_groq", return_value=payload) as mocked:
                first = self.client.get(reverse("sensei_hud"))
                self.assertEqual(mocked.call_count, 1)
                self.assertContains(
                    first,
                    "Finish the dawn drill before the day spreads thin, hunter.",
                )
                second = self.client.get(reverse("sensei_hud"))
                self.assertEqual(mocked.call_count, 1)
                self.assertNotContains(second, "[ SYSTEM ] MORNING BRIEFING")
                third = self.client.get(reverse("today_schedule"))
                self.assertEqual(mocked.call_count, 1)
                self.assertNotContains(third, "[ SYSTEM ] MORNING BRIEFING")
        row = MorningBriefing.objects.get(user=self.user)
        self.assertFalse(row.used_fallback)
        self.assertIn("dawn drill", row.focus_line)

    def test_reload_after_fallback_does_not_call_groq_again(self):
        with override_settings(GROQ_API_KEY="test-key"):
            with patch(
                "sensei.client.call_groq",
                side_effect=RuntimeError("down"),
            ) as mocked:
                self.client.get(reverse("sensei_hud"))
                self.assertEqual(mocked.call_count, 1)
                self.client.get(reverse("sensei_hud"))
                self.assertEqual(mocked.call_count, 1)


@override_settings(GROQ_API_KEY="", TIME_ZONE="Africa/Johannesburg")
class MorningBriefingDayRolloverTests(TestCase):
    """Midnight in Africa/Johannesburg opens a new briefing."""

    def setUp(self):
        self.user = User.objects.create_user("midnighthunter", password="test-pass-123")
        grant_full_unlock(self.user)
        self.client.login(username="midnighthunter", password="test-pass-123")

    def test_day_rollover_at_midnight_sast(self):
        before = _aware(2026, 3, 10, 23, 50)
        after = _aware(2026, 3, 11, 0, 5)

        with patch("django.utils.timezone.now", return_value=before):
            first = self.client.get(reverse("sensei_hud"))
            self.assertContains(first, "[ SYSTEM ] MORNING BRIEFING")
            again = self.client.get(reverse("sensei_hud"))
            self.assertNotContains(again, "[ SYSTEM ] MORNING BRIEFING")

        self.assertTrue(
            MorningBriefing.objects.filter(
                user=self.user,
                date=date(2026, 3, 10),
                briefing_seen=True,
            ).exists()
        )

        with patch("django.utils.timezone.now", return_value=after):
            next_day = self.client.get(reverse("sensei_hud"))
            self.assertContains(next_day, "[ SYSTEM ] MORNING BRIEFING")
            later = self.client.get(reverse("sensei_hud"))
            self.assertNotContains(later, "[ SYSTEM ] MORNING BRIEFING")

        self.assertEqual(
            MorningBriefing.objects.filter(user=self.user).count(),
            2,
        )
        self.assertTrue(
            MorningBriefing.objects.filter(
                user=self.user,
                date=date(2026, 3, 11),
                briefing_seen=True,
            ).exists()
        )


@override_settings(GROQ_API_KEY="", TIME_ZONE="Africa/Johannesburg")
class MorningBriefingEssentialPickTests(TestCase):
    """Mitoshi's morning Essential pick is deterministic and once per day."""

    def setUp(self):
        self.user = User.objects.create_user("pickhunter", password="test-pass-123")
        grant_full_unlock(self.user)
        self.client.login(username="pickhunter", password="test-pass-123")
        self.today = timezone.localdate()
        DaySchedule.objects.create(
            user=self.user,
            date=self.today,
            start_time=time(9, 0),
            day_started=True,
        )
        self.workout = Quest.objects.create(
            user=self.user,
            title="Dawn workout",
            scheduled_date=self.today,
            category=Quest.FLEXIBLE,
            is_workout=True,
        )
        self.must = Quest.objects.create(
            user=self.user,
            title="Deep work",
            scheduled_date=self.today,
            category=Quest.FLEXIBLE,
        )
        self.later = Quest.objects.create(
            user=self.user,
            title="Inbox zero",
            scheduled_date=self.today,
            category=Quest.OPTIONAL,
        )
        self.tomorrow = Quest.objects.create(
            user=self.user,
            title="Tomorrow essay",
            scheduled_date=self.today + timedelta(days=1),
            category=Quest.OPTIONAL,
        )

    def test_briefing_lists_pick_step_with_locked_workout(self):
        response = self.client.get(reverse("sensei_hud"))
        self.assertContains(response, "Which must happen today, hunter?")
        self.assertContains(response, "Dawn workout")
        self.assertContains(response, "WORKOUT · ESSENTIAL")
        self.assertContains(response, "Deep work")
        self.assertContains(response, "Inbox zero")
        self.assertContains(response, "Lock today's Essentials")
        self.assertContains(response, "Skip for today")
        self.workout.refresh_from_db()
        self.assertEqual(self.workout.category, Quest.ESSENTIAL)

    def test_submit_sets_ticked_essential_and_unticked_flexible(self):
        self.client.get(reverse("sensei_hud"))
        response = self.client.post(
            reverse("briefing_essential_pick"),
            {
                "essential_ids": [str(self.must.id)],
                "next": reverse("sensei_hud"),
            },
            follow=True,
        )
        self.must.refresh_from_db()
        self.later.refresh_from_db()
        self.workout.refresh_from_db()
        self.tomorrow.refresh_from_db()
        self.assertEqual(self.must.category, Quest.ESSENTIAL)
        self.assertEqual(self.later.category, Quest.FLEXIBLE)
        self.assertEqual(self.workout.category, Quest.ESSENTIAL)
        self.assertEqual(self.tomorrow.category, Quest.OPTIONAL)
        row = MorningBriefing.objects.get(user=self.user, date=self.today)
        self.assertTrue(row.essential_pick_recorded)
        self.assertFalse(row.essential_pick_skipped)
        self.assertContains(response, "[ SYSTEM ] MORNING BRIEFING")
        self.assertNotContains(response, "Which must happen today, hunter?")

    def test_pick_is_once_per_local_day(self):
        self.client.post(
            reverse("briefing_essential_pick"),
            {"essential_ids": [str(self.must.id)]},
        )
        self.client.post(
            reverse("briefing_essential_pick"),
            {"essential_ids": [str(self.later.id)]},
        )
        self.must.refresh_from_db()
        self.later.refresh_from_db()
        self.assertEqual(self.must.category, Quest.ESSENTIAL)
        self.assertEqual(self.later.category, Quest.FLEXIBLE)
        self.assertEqual(
            MorningBriefing.objects.filter(user=self.user, date=self.today).count(),
            1,
        )

    def test_skip_leaves_tiers_unchanged(self):
        self.must.category = Quest.FLEXIBLE
        self.must.save(update_fields=["category"])
        self.later.category = Quest.OPTIONAL
        self.later.save(update_fields=["category"])
        self.client.post(
            reverse("briefing_essential_pick"),
            {"skip": "1"},
        )
        self.must.refresh_from_db()
        self.later.refresh_from_db()
        self.workout.refresh_from_db()
        self.assertEqual(self.must.category, Quest.FLEXIBLE)
        self.assertEqual(self.later.category, Quest.OPTIONAL)
        self.assertEqual(self.workout.category, Quest.ESSENTIAL)
        row = MorningBriefing.objects.get(user=self.user, date=self.today)
        self.assertTrue(row.essential_pick_recorded)
        self.assertTrue(row.essential_pick_skipped)

    def test_workout_cannot_be_demoted(self):
        self.client.post(
            reverse("briefing_essential_pick"),
            {"essential_ids": []},
        )
        self.workout.refresh_from_db()
        self.assertTrue(self.workout.is_workout)
        self.assertEqual(self.workout.category, Quest.ESSENTIAL)
        self.workout.category = Quest.FLEXIBLE
        self.workout.save()
        self.workout.refresh_from_db()
        self.assertEqual(self.workout.category, Quest.ESSENTIAL)

    def test_pick_does_not_call_groq(self):
        with override_settings(GROQ_API_KEY="test-key"):
            with patch("sensei.client.call_groq") as mocked:
                mocked.return_value = '{"focus": "Hold the line, hunter."}'
                self.client.get(reverse("sensei_hud"))
                calls_after_briefing = mocked.call_count
                self.client.post(
                    reverse("briefing_essential_pick"),
                    {"essential_ids": [str(self.must.id)]},
                )
                self.assertEqual(mocked.call_count, calls_after_briefing)

    def test_greeting_follows_local_hour(self):
        self.assertIn("morning", greeting_for_hour(8).lower())
        self.assertIn("underway", greeting_for_hour(14).lower())
        self.assertIn("Evening", greeting_for_hour(19))
        self.assertNotIn("Player", greeting_for_hour(8))


@override_settings(GROQ_API_KEY="", TIME_ZONE="Africa/Johannesburg")
class MorningBriefingStreakLabelTests(TestCase):
    """The STREAK section uses day/days, not the compact ×N HUD form."""

    def setUp(self):
        self.user = User.objects.create_user("streakhunter", password="test-pass-123")
        grant_full_unlock(self.user)
        self.client.login(username="streakhunter", password="test-pass-123")

    def _clear_days(self, count):
        today = timezone.localdate()
        for offset in range(count):
            day = today - timedelta(days=offset)
            DaySchedule.objects.create(
                user=self.user,
                date=day,
                is_cleared=True,
                day_started=True,
            )
            Quest.objects.create(
                user=self.user,
                title=f"Essential {offset}",
                scheduled_date=day,
                category=Quest.ESSENTIAL,
                is_completed=True,
            )

    def test_streak_label_pluralization(self):
        self.assertEqual(streak_days_label(0), "0 days")
        self.assertEqual(streak_days_label(1), "1 day")
        self.assertEqual(streak_days_label(2), "2 days")
        self.assertEqual(streak_days_label(5), "5 days")

    def test_zero_day_streak_on_briefing(self):
        response = self.client.get(reverse("sensei_hud"))
        self.assertContains(response, "STREAK")
        self.assertContains(response, "0 days")
        self.assertNotContains(response, "STREAK ×0")

    def test_one_day_streak_on_briefing(self):
        self._clear_days(1)
        response = self.client.get(reverse("sensei_hud"))
        self.assertContains(response, "1 day")
        self.assertNotContains(response, "1 days")
        self.assertNotContains(response, "STREAK ×1")

    def test_multi_day_streak_on_briefing(self):
        self._clear_days(3)
        response = self.client.get(reverse("sensei_hud"))
        self.assertContains(response, "3 days")
        self.assertNotContains(response, "STREAK ×3")
