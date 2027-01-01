"""Tests for One More, pain flags, and the Hard Thing First bonus."""

from datetime import date, datetime, time, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from quests.models import Exercise, HardThingFirstAward, OneMoreSet, QuestExercise
from quests.workouts import apply_missed_workout_penalties
from sensei.models import RestrictionState
from sensei.services import get_active_restriction
from sensei.unlocks import grant_full_unlock

from .tests_workouts import _start_day, _workout


SAST = ZoneInfo("Africa/Johannesburg")


def _aware(year, month, day, hour, minute=0):
    """Aware datetime in Africa/Johannesburg."""

    return datetime(year, month, day, hour, minute, tzinfo=SAST)


def _tick_all(client, quest):
    """Mark every exercise on a workout quest done."""

    for item in quest.workout_items():
        if not item.is_done:
            client.post(reverse("toggle_quest_exercise", args=[quest.id, item.id]))


@override_settings(GROQ_API_KEY="", TIME_ZONE="Africa/Johannesburg")
class OneMoreAndPainTests(TestCase):
    """Optional extra sets, exclusions, and pain flags with no penalty."""

    def setUp(self):
        self.user = User.objects.create_user("tough", password="test-pass-123")
        grant_full_unlock(self.user)
        self.client.login(username="tough", password="test-pass-123")
        _start_day(self.user)
        self.push_up = Exercise.objects.get(slug="push-up")
        self.squat = Exercise.objects.get(slug="squat")
        self.mobility = Exercise.objects.get(slug="mobility-flow")
        self.jacks = Exercise.objects.get(slug="jumping-jacks")

    def test_one_more_xp_awarded_once(self):
        quest = _workout(self.user, exercises=[self.push_up, self.squat])
        _tick_all(self.client, quest)
        detail = self.client.get(reverse("quest_detail", args=[quest.id]))
        self.assertContains(detail, "[ ONE MORE ]")
        self.assertContains(detail, "One more set?")
        self.assertContains(detail, "lie your mind tells")
        item = quest.workout_items()[0]
        self.client.post(
            reverse("accept_one_more_set", args=[quest.id]),
            {"item_id": item.id},
        )
        self.assertTrue(OneMoreSet.objects.filter(quest=quest).exists())
        self.client.post(reverse("complete_one_more_set", args=[quest.id]))
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.xp, 10)
        self.client.post(reverse("complete_one_more_set", args=[quest.id]))
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.xp, 10)
        row = OneMoreSet.objects.get(quest=quest)
        self.assertTrue(row.is_done)
        self.assertEqual(row.xp_awarded, 10)

    def test_one_more_excludes_mobility_cardio_pain_and_rest_day(self):
        mixed = _workout(
            self.user,
            title="Mixed",
            exercises=[self.push_up, self.mobility, self.jacks],
        )
        _tick_all(self.client, mixed)
        detail = self.client.get(reverse("quest_detail", args=[mixed.id]))
        self.assertContains(detail, "[ ONE MORE ]")
        self.assertContains(detail, "Push-up")
        self.assertNotContains(detail, 'value="%s"' % mixed.workout_items()[1].id)
        self.client.post(
            reverse("accept_one_more_set", args=[mixed.id]),
            {"item_id": mixed.workout_items()[1].id},
        )
        self.assertFalse(OneMoreSet.objects.filter(quest=mixed).exists())
        self.client.post(
            reverse("accept_one_more_set", args=[mixed.id]),
            {"item_id": mixed.workout_items()[2].id},
        )
        self.assertFalse(OneMoreSet.objects.filter(quest=mixed).exists())

        pain_quest = _workout(self.user, title="Pain day", exercises=[self.squat])
        squat_row = pain_quest.workout_items()[0]
        self.client.post(
            reverse("toggle_exercise_pain", args=[pain_quest.id, squat_row.id])
        )
        _tick_all(self.client, pain_quest)
        blocked = self.client.get(reverse("quest_detail", args=[pain_quest.id]))
        self.assertNotContains(blocked, "[ ONE MORE ]")
        self.assertContains(blocked, "Pain")

        rest_day = date(2026, 3, 15)  # Sunday
        self.user.profile.rest_days = [6]
        self.user.profile.save(update_fields=["rest_days"])
        rest_quest = _workout(
            self.user,
            title="Sunday press",
            day=rest_day,
            exercises=[self.push_up],
        )
        _tick_all(self.client, rest_quest)
        rest_page = self.client.get(reverse("quest_detail", args=[rest_quest.id]))
        self.assertNotContains(rest_page, "[ ONE MORE ]")

    def test_pain_flags_cause_no_penalty(self):
        before = _aware(2026, 3, 10, 10, 0)
        after = _aware(2026, 3, 11, 0, 5)
        with patch("django.utils.timezone.now", return_value=before):
            quest = _workout(
                self.user,
                title="Flagged press",
                day=date(2026, 3, 10),
                exercises=[self.push_up],
            )
            item = quest.workout_items()[0]
            self.client.post(
                reverse("toggle_exercise_pain", args=[quest.id, item.id])
            )
            item.refresh_from_db()
            self.assertTrue(item.pain_flagged)
            self.assertIsNone(get_active_restriction(self.user))
            self.assertEqual(
                RestrictionState.objects.filter(user=self.user).count(),
                0,
            )

        with patch("django.utils.timezone.now", return_value=after):
            apply_missed_workout_penalties(
                self.user,
                today=date(2026, 3, 11),
                now=after,
            )
            self.assertIsNone(get_active_restriction(self.user))
            quest.refresh_from_db()
            self.assertFalse(quest.workout_penalty_applied)
            page = self.client.get(reverse("quest_detail", args=[quest.id]))
            self.assertContains(page, "Pain, numbness, or tingling means stop")
            self.assertContains(page, "No penalty")

    def test_decline_one_more_has_no_effect(self):
        quest = _workout(self.user, exercises=[self.push_up])
        _tick_all(self.client, quest)
        start_xp = self.user.profile.xp
        self.client.post(reverse("decline_one_more_set", args=[quest.id]))
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.xp, start_xp)
        self.assertFalse(OneMoreSet.objects.filter(quest=quest).exists())
        page = self.client.get(reverse("quest_detail", args=[quest.id]))
        self.assertNotContains(page, "[ ONE MORE ]")
        self.assertIsNone(get_active_restriction(self.user))


@override_settings(GROQ_API_KEY="", TIME_ZONE="Africa/Johannesburg")
class HardThingFirstTests(TestCase):
    """+5 XP before noon SAST, once per day, with an exclusive 12:00 boundary."""

    def setUp(self):
        self.user = User.objects.create_user("dawn", password="test-pass-123")
        grant_full_unlock(self.user)
        self.client.login(username="dawn", password="test-pass-123")
        self.push_up = Exercise.objects.get(slug="push-up")
        self.squat = Exercise.objects.get(slug="squat")

    def _complete_at(self, when, title="Dawn press"):
        day = when.date()
        _start_day(self.user, day)
        quest = _workout(
            self.user,
            title=title,
            day=day,
            exercises=[self.push_up],
        )
        with patch("django.utils.timezone.now", return_value=when):
            _tick_all(self.client, quest)
            self.client.post(reverse("toggle_quest_complete", args=[quest.id]))
        quest.refresh_from_db()
        return quest

    def test_boundary_1159_awards_and_1200_does_not(self):
        morning = _aware(2026, 3, 10, 11, 59)
        with patch("django.utils.timezone.now", return_value=morning):
            _start_day(self.user, morning.date())
            hint_quest = _workout(
                self.user,
                title="Hint press",
                day=morning.date(),
                exercises=[self.squat],
            )
            hint = self.client.get(reverse("quest_detail", args=[hint_quest.id]))
            self.assertContains(hint, "Hard thing first")

        self._complete_at(morning, title="Before noon")
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.xp, 15)
        self.assertTrue(
            HardThingFirstAward.objects.filter(
                user=self.user, date=date(2026, 3, 10)
            ).exists()
        )

        noon_user = User.objects.create_user("noon", password="test-pass-123")
        grant_full_unlock(noon_user)
        self.client.login(username="noon", password="test-pass-123")
        noon = _aware(2026, 3, 10, 12, 0)
        with patch("django.utils.timezone.now", return_value=noon):
            _start_day(noon_user, noon.date())
            quest = _workout(
                noon_user,
                title="Noon press",
                day=noon.date(),
                exercises=[self.push_up],
            )
            hint = self.client.get(reverse("quest_detail", args=[quest.id]))
            self.assertNotContains(hint, "Hard thing first")
            _tick_all(self.client, quest)
            self.client.post(reverse("toggle_quest_complete", args=[quest.id]))
        noon_user.profile.refresh_from_db()
        self.assertEqual(noon_user.profile.xp, 10)
        self.assertFalse(
            HardThingFirstAward.objects.filter(
                user=noon_user, date=date(2026, 3, 10)
            ).exists()
        )

    def test_hard_thing_first_awarded_once_per_day(self):
        first = _aware(2026, 3, 11, 8, 0)
        self._complete_at(first, title="First workout")
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.xp, 15)
        second_quest = _workout(
            self.user,
            title="Second workout",
            day=first.date(),
            exercises=[self.squat],
        )
        with patch("django.utils.timezone.now", return_value=first + timedelta(minutes=20)):
            _tick_all(self.client, second_quest)
            self.client.post(reverse("toggle_quest_complete", args=[second_quest.id]))
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.xp, 25)
        self.assertEqual(
            HardThingFirstAward.objects.filter(
                user=self.user, date=date(2026, 3, 11)
            ).count(),
            1,
        )
