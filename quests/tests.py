"""Tests for the daily Report button and quest completion."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from sensei.unlocks import grant_full_unlock

from .forms import QuestForm
from .models import DaySchedule, Quest
from .scheduling import is_quest_overdue, quest_end_datetime


class ReportDailyQuestsTests(TestCase):
    """POST /report-daily-quests/ completes flagged quests once."""

    def setUp(self):
        """Two users, so tests can prove one account cannot touch the other."""

        self.user = User.objects.create_user(
            username="tony",
            password="test-pass-123",
        )
        self.other = User.objects.create_user(
            username="other",
            password="test-pass-123",
        )
        self.client.login(username="tony", password="test-pass-123")
        grant_full_unlock(self.user)
        grant_full_unlock(self.other)

    def _make_quest(self, user=None, title="LeetCode", **kwargs):
        """Create a quest, flagged for the daily report unless overridden."""

        fields = {
            "user": user or self.user,
            "title": title,
            "scheduled_date": timezone.localdate(),
            "is_daily_report": True,
        }
        fields.update(kwargs)
        return Quest.objects.create(**fields)

    def _points(self, user=None):
        """Read the saved point total, not a stale in-memory copy."""

        profile_user = user or self.user
        profile_user.profile.refresh_from_db()
        return profile_user.profile.points

    def test_post_completes_flagged_incomplete_quests(self):
        """Three flagged quests complete, with completed_at and +10 each."""

        titles = ("LeetCode", "GitHub contribution", "Stretch")
        quests = [self._make_quest(title=title) for title in titles]
        # An ordinary quest on the same day must be left alone.
        plain = self._make_quest(title="Read docs", is_daily_report=False)
        schedule = DaySchedule.objects.create(
            user=self.user,
            date=timezone.localdate(),
            day_started=True,
        )
        before = Quest.objects.count()

        response = self.client.post(
            reverse("report_daily_quests"), follow=True
        )

        self.assertRedirects(
            response,
            reverse("today_schedule"),
            fetch_redirect_response=False,
        )
        self.assertContains(response, "Reported 3 daily quests.")

        for quest in quests:
            quest.refresh_from_db()
            self.assertTrue(quest.is_completed)
            self.assertIsNotNone(quest.completed_at)

        plain.refresh_from_db()
        self.assertFalse(plain.is_completed)
        self.assertIsNone(plain.completed_at)

        self.assertEqual(self._points(), 30)
        # The report completes quests. It does not create any, and
        # it does not clear the day.
        self.assertEqual(Quest.objects.count(), before)
        schedule.refresh_from_db()
        self.assertFalse(schedule.is_cleared)

    def test_already_complete_quests_and_points_stay_put(self):
        """A finished quest is not toggled off and is not paid twice."""

        completed_at = timezone.now() - timedelta(hours=3)
        done = self._make_quest(
            title="LeetCode",
            is_completed=True,
            completed_at=completed_at,
        )
        pending = self._make_quest(title="GitHub contribution")
        # The finished quest already paid its 10 points.
        self.user.profile.points = 10
        self.user.profile.save(update_fields=["points"])

        self.client.post(reverse("report_daily_quests"))

        done.refresh_from_db()
        pending.refresh_from_db()
        self.assertTrue(done.is_completed)
        self.assertEqual(done.completed_at, completed_at)
        self.assertTrue(pending.is_completed)
        self.assertIsNotNone(pending.completed_at)
        # 10 already banked, plus 10 for the one quest that was open.
        self.assertEqual(self._points(), 20)

    def test_failed_quests_are_skipped(self):
        """A failed flagged quest stays failed and awards nothing."""

        failed = self._make_quest(title="Stretch", is_failed=True)
        pending = self._make_quest(title="LeetCode")

        self.client.post(reverse("report_daily_quests"))

        failed.refresh_from_db()
        pending.refresh_from_db()
        self.assertTrue(failed.is_failed)
        self.assertFalse(failed.is_completed)
        self.assertIsNone(failed.completed_at)
        self.assertTrue(pending.is_completed)
        self.assertEqual(self._points(), 10)

    def test_fewer_than_three_flagged_still_completes(self):
        """One flagged quest is enough. Missing ones are not created."""

        quest = self._make_quest(title="LeetCode")
        before = Quest.objects.count()

        response = self.client.post(
            reverse("report_daily_quests"), follow=True
        )

        quest.refresh_from_db()
        self.assertTrue(quest.is_completed)
        self.assertIsNotNone(quest.completed_at)
        self.assertEqual(self._points(), 10)
        self.assertEqual(Quest.objects.count(), before)
        self.assertContains(response, "Reported 1 daily quest.")

    def test_only_today_and_this_user_are_touched(self):
        """Yesterday, tomorrow, and another user's quests stay open."""

        today = timezone.localdate()
        mine = self._make_quest(title="LeetCode")
        yesterday = self._make_quest(
            title="Yesterday LeetCode",
            scheduled_date=today - timedelta(days=1),
        )
        tomorrow = self._make_quest(
            title="Tomorrow stretch",
            scheduled_date=today + timedelta(days=1),
        )
        theirs = self._make_quest(
            user=self.other,
            title="Their GitHub",
        )

        self.client.post(reverse("report_daily_quests"))

        mine.refresh_from_db()
        yesterday.refresh_from_db()
        tomorrow.refresh_from_db()
        theirs.refresh_from_db()
        self.assertTrue(mine.is_completed)
        self.assertFalse(yesterday.is_completed)
        self.assertFalse(tomorrow.is_completed)
        self.assertFalse(theirs.is_completed)
        self.assertEqual(self._points(), 10)
        self.assertEqual(self._points(self.other), 0)

    def test_get_is_a_noop(self):
        """GET redirects and does not complete anything or award points."""

        quest = self._make_quest()

        response = self.client.get(reverse("report_daily_quests"))

        self.assertRedirects(response, reverse("today_schedule"))
        quest.refresh_from_db()
        self.assertFalse(quest.is_completed)
        self.assertIsNone(quest.completed_at)
        self.assertEqual(self._points(), 0)

    def test_login_required(self):
        """Anonymous POST is redirected to login and changes nothing."""

        self.client.logout()
        quest = self._make_quest()

        response = self.client.post(reverse("report_daily_quests"))

        self.assertRedirects(
            response,
            "/sensei/welcome/?next=/report-daily-quests/",
        )
        quest.refresh_from_db()
        self.assertFalse(quest.is_completed)
        self.assertEqual(self._points(), 0)

    def test_report_button_only_after_the_day_starts(self):
        """The button sits in the post-start action row, on today only."""

        today = timezone.localdate()
        before = self.client.get(reverse("today_schedule"))
        self.assertNotContains(before, "report-daily-quests")

        # The page view above already created today's row.
        schedule = DaySchedule.objects.get(user=self.user, date=today)
        schedule.day_started = True
        schedule.save(update_fields=["day_started"])
        started = self.client.get(reverse("today_schedule"))
        self.assertContains(started, 'action="/report-daily-quests/"')

        yesterday = today - timedelta(days=1)
        other_day = self.client.get(
            reverse(
                "today_schedule_dated",
                args=[yesterday.year, yesterday.month, yesterday.day],
            )
        )
        self.assertNotContains(other_day, "report-daily-quests")

    def test_quest_form_includes_daily_report_flag(self):
        """The add-quest form can tick the flag that the button matches."""

        page = self.client.get(reverse("add_quest"))
        self.assertContains(page, "Include in daily report")

        form = QuestForm(
            data={
                "title": "LeetCode",
                "goal": "",
                "category": Quest.ESSENTIAL,
                "scheduled_date": timezone.localdate().isoformat(),
                "start_time": "09:30",
                "duration_minutes": "30",
                "notes": "",
                "is_daily_report": "on",
            },
            user=self.user,
        )
        self.assertTrue(form.is_valid(), form.errors)
        quest = form.save(commit=False)
        quest.user = self.user
        quest.save()
        self.assertTrue(quest.is_daily_report)

    def test_toggle_complete_still_awards_points_once(self):
        """The shared helper did not change the single-quest toggle."""

        quest = self._make_quest(is_daily_report=False)
        url = reverse("toggle_quest_complete", args=[quest.id])

        self.client.post(url)
        quest.refresh_from_db()
        self.assertTrue(quest.is_completed)
        self.assertIsNotNone(quest.completed_at)
        self.assertEqual(self._points(), 10)

        self.client.post(url)
        quest.refresh_from_db()
        self.assertFalse(quest.is_completed)
        self.assertIsNone(quest.completed_at)
        self.assertEqual(self._points(), 0)


class FirstRunWelcomeTests(TestCase):
    """Brand-new accounts get a welcome card instead of empty clutter."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="newbie",
            password="test-pass-123",
        )
        self.client.login(username="newbie", password="test-pass-123")

    def _speak_with_mitoshi(self):
        """A first Sensei message opens Daily Quests for a fresh hunter."""

        self.client.post(reverse("sensei_chat"), {"message": "I am ready to train."})

    def test_new_user_sees_welcome_card_instead_of_empty_clutter(self):
        """Zero-quest users meet Mitoshi first; TODAY stays locked until they speak."""

        locked = self.client.get(reverse("today_schedule"), follow=True)
        self.assertContains(locked, "[ SYSTEM AWAKENING ]")
        self.assertContains(locked, "[ LOCKED ] Speak with Mitoshi to open Daily Quests.")
        self.assertContains(locked, "LOCK")

        self._speak_with_mitoshi()
        response = self.client.get(reverse("today_schedule"))

        self.assertContains(response, "[ SYSTEM AWAKENING ]")
        self.assertContains(response, "MITOSHI SENSEI")
        self.assertContains(response, "I am Mitoshi. Let us set your first day.")
        self.assertContains(response, "mitoshi-portrait.jpg")
        self.assertContains(response, "[ STARTER PACK ]")
        self.assertContains(response, "One tap adds 3 starter quests")
        self.assertContains(response, "BEGIN")
        self.assertNotContains(response, "Start My Day")
        self.assertNotContains(response, "0 / 0 min")
        self.assertNotContains(response, "No flexible quests today.")
        self.assertNotContains(response, "No optional quests today.")
        self.assertNotContains(response, "Clear day")
        self.assertNotContains(response, "report-daily-quests")
        # Empty day notes stay collapsed so they do not crowd the phone.
        self.assertNotContains(response, '<details class="day-notes" open>')

    def test_returning_user_still_sees_start_my_day_gate(self):
        """Users who already have quests keep the existing start gate."""

        Quest.objects.create(
            user=self.user,
            title="LeetCode",
            scheduled_date=timezone.localdate(),
        )

        response = self.client.get(reverse("today_schedule"))

        self.assertContains(response, "Start My Day")
        self.assertNotContains(response, "[ SYSTEM AWAKENING ]")

    def test_quick_start_creates_quest_starts_day_and_redirects(self):
        """The first-quest form sets start time, starts today, and saves."""

        self._speak_with_mitoshi()
        response = self.client.post(
            reverse("quick_start_first_quest"),
            {
                "title": "Plan today's top priority",
                "start_time": "08:15",
                "duration_minutes": "20",
            },
        )

        self.assertRedirects(response, reverse("today_schedule"))

        quest = Quest.objects.get(user=self.user)
        self.assertEqual(quest.title, "Plan today's top priority")
        self.assertEqual(quest.category, Quest.ESSENTIAL)
        self.assertEqual(quest.scheduled_date, timezone.localdate())
        self.assertEqual(quest.duration_minutes, 20)

        schedule = DaySchedule.objects.get(
            user=self.user, date=timezone.localdate()
        )
        self.assertTrue(schedule.day_started)
        self.assertEqual(schedule.start_time.hour, 8)
        self.assertEqual(schedule.start_time.minute, 15)

        live = self.client.get(reverse("today_schedule"))
        # Django escapes the apostrophe in the rendered title.
        self.assertContains(live, "top priority")
        self.assertNotContains(live, "[ SYSTEM AWAKENING ]")

    def test_starter_pack_post_creates_three_quests_and_starts_day(self):
        """One tap loads three Essential starters and opens the live day."""

        self._speak_with_mitoshi()
        response = self.client.post(reverse("load_starter_quests"))

        self.assertRedirects(response, reverse("today_schedule"))

        quests = list(
            Quest.objects.filter(
                user=self.user, scheduled_date=timezone.localdate()
            ).order_by("order")
        )
        self.assertEqual(len(quests), 3)
        self.assertEqual(
            [quest.title for quest in quests],
            [
                "Plan today's top priority",
                "Deep work block",
                "End-of-day review",
            ],
        )
        self.assertEqual(
            [quest.duration_minutes for quest in quests],
            [15, 60, 15],
        )
        for quest in quests:
            self.assertEqual(quest.category, Quest.ESSENTIAL)
            self.assertTrue(quest.is_daily_report)

        schedule = DaySchedule.objects.get(
            user=self.user, date=timezone.localdate()
        )
        self.assertTrue(schedule.day_started)

        live = self.client.get(reverse("today_schedule"))
        self.assertContains(live, "Deep work block")
        self.assertContains(live, "[ CLEAR DAY ]")
        # Report stays locked until the hunter submits a first judgment.
        self.assertNotContains(live, 'action="/report-daily-quests/"')

    def test_starter_pack_get_is_a_noop(self):
        """GET redirects and does not create quests or start the day."""

        self._speak_with_mitoshi()
        response = self.client.get(reverse("load_starter_quests"))

        self.assertRedirects(response, reverse("today_schedule"))
        self.assertEqual(Quest.objects.filter(user=self.user).count(), 0)
        self.assertFalse(
            DaySchedule.objects.filter(
                user=self.user,
                date=timezone.localdate(),
                day_started=True,
            ).exists()
        )


class SystemHudScreenTests(TestCase):
    """The redesigned screens keep real data and existing routes."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="MostOddUser",
            password="test-pass-123",
        )
        self.client.login(username="MostOddUser", password="test-pass-123")
        grant_full_unlock(self.user)

    def test_login_page_uses_system_login_hud(self):
        self.client.logout()
        response = self.client.get(reverse("login"))
        self.assertContains(response, "STATUS WINDOW")
        self.assertContains(response, "Turn your day into quests. Build your streak.")
        self.assertContains(response, "[ SYSTEM LOGIN ]")
        self.assertContains(response, "LOG IN")
        self.assertContains(response, "SIGN UP")

    def test_signup_page_matches_system_styling(self):
        self.client.logout()
        response = self.client.get(reverse("signup"))
        self.assertContains(response, "[ SYSTEM SIGN UP ]")
        self.assertContains(response, "Turn your day into quests. Build your streak.")

    def test_daily_quest_hud_shows_real_points_and_report(self):
        today = timezone.localdate()
        DaySchedule.objects.create(
            user=self.user,
            date=today,
            day_started=True,
        )
        Quest.objects.create(
            user=self.user,
            title="Morning workout",
            scheduled_date=today,
            duration_minutes=45,
            is_daily_report=True,
        )
        self.user.profile.points = 40
        self.user.profile.save(update_fields=["points"])

        response = self.client.get(reverse("today_schedule"))
        self.assertContains(response, "[ DAILY QUEST ]")
        self.assertContains(response, "POINTS")
        self.assertContains(response, "40")
        self.assertContains(response, "[ REPORT ]")
        self.assertContains(response, "Morning workout")
        self.assertContains(response, "[ CLEAR DAY ]")
        self.assertContains(response, "TODAY")
        self.assertContains(response, "GOALS")
        self.assertContains(response, "STATUS")

    def test_focus_page_shows_system_notification_and_reward(self):
        quest = Quest.objects.create(
            user=self.user,
            title="Frontline prep",
            scheduled_date=timezone.localdate(),
            duration_minutes=60,
        )
        response = self.client.get(reverse("focus_quest", args=[quest.id]))
        self.assertContains(response, "[ SYSTEM NOTIFICATION ]")
        self.assertContains(response, "CURRENT OBJECTIVE")
        self.assertContains(response, "Frontline prep")
        self.assertContains(response, "PAUSE")
        self.assertContains(response, "COMPLETE")
        self.assertContains(response, "EXIT FOCUS")
        self.assertContains(response, "Reward on completion: +10 points")
        self.assertContains(response, "focus-ring-progress")


# Africa/Johannesburg has no DST, so a fixed offset is enough to
# pin "now" without depending on the machine clock.
JOHANNESBURG = ZoneInfo("Africa/Johannesburg")


def _jhb(year, month, day, hour, minute):
    """Build an aware datetime in the app's local time zone."""

    return datetime(year, month, day, hour, minute, tzinfo=JOHANNESBURG)


class QuestOverdueOvernightTests(TestCase):
    """Overnight quests stay open until their real end, next calendar day."""

    def test_end_datetime_uses_johannesburg_and_rolls_past_midnight(self):
        """23:00–01:00 ends at 01:00 the next day in Africa/Johannesburg."""

        end_at = quest_end_datetime(
            date(2026, 12, 30),
            time(23, 0),
            time(1, 0),
        )

        self.assertTrue(timezone.is_aware(end_at))
        self.assertEqual(end_at, _jhb(2026, 12, 31, 1, 0))
        self.assertEqual(str(end_at.tzinfo), "Africa/Johannesburg")

    def test_overnight_quest_not_overdue_at_2330_same_evening(self):
        """A 23:00–01:00 quest is still running at 23:30."""

        self.assertFalse(
            is_quest_overdue(
                date(2026, 12, 30),
                time(23, 0),
                time(1, 0),
                now=_jhb(2026, 12, 30, 23, 30),
            )
        )

    def test_overnight_quest_not_overdue_at_0030_next_day(self):
        """After midnight the same overnight block is still in progress."""

        self.assertFalse(
            is_quest_overdue(
                date(2026, 12, 30),
                time(23, 0),
                time(1, 0),
                now=_jhb(2026, 12, 31, 0, 30),
            )
        )

    def test_overnight_quest_overdue_at_0130_next_day(self):
        """Once 01:00 has passed on the next day, the quest is overdue."""

        self.assertTrue(
            is_quest_overdue(
                date(2026, 12, 30),
                time(23, 0),
                time(1, 0),
                now=_jhb(2026, 12, 31, 1, 30),
            )
        )

    def test_same_day_quest_behavior_is_unchanged(self):
        """A normal 09:00–10:00 quest is open before 10:00 and overdue after."""

        scheduled = date(2026, 12, 31)
        start = time(9, 0)
        end = time(10, 0)

        self.assertEqual(
            quest_end_datetime(scheduled, start, end),
            _jhb(2026, 12, 31, 10, 0),
        )
        self.assertFalse(
            is_quest_overdue(
                scheduled, start, end, now=_jhb(2026, 12, 31, 9, 30)
            )
        )
        self.assertTrue(
            is_quest_overdue(
                scheduled, start, end, now=_jhb(2026, 12, 31, 10, 30)
            )
        )

    def test_previous_day_overnight_quest_uses_its_own_schedule_date(self):
        """End-before-start on yesterday's board ends this morning, not last night."""

        yesterday = date(2026, 12, 30)
        start = time(23, 0)
        end = time(1, 0)

        # Clock-only checks treat 01:00 as already past at 23:30 on
        # the 30th, and treat 01:00 on the 31st as belonging to the
        # 30th morning. Both of those readings are wrong.
        self.assertFalse(
            is_quest_overdue(
                yesterday, start, end, now=_jhb(2026, 12, 30, 23, 30)
            )
        )
        self.assertFalse(
            is_quest_overdue(
                yesterday, start, end, now=_jhb(2026, 12, 31, 0, 30)
            )
        )
        self.assertTrue(
            is_quest_overdue(
                yesterday, start, end, now=_jhb(2026, 12, 31, 1, 30)
            )
        )

    def test_equal_start_and_end_also_rolls_to_the_next_day(self):
        """When end equals start, the block is treated as wrapping midnight."""

        end_at = quest_end_datetime(
            date(2026, 12, 30),
            time(23, 0),
            time(23, 0),
        )
        self.assertEqual(end_at, _jhb(2026, 12, 31, 23, 0))
        self.assertFalse(
            is_quest_overdue(
                date(2026, 12, 30),
                time(23, 0),
                time(23, 0),
                now=_jhb(2026, 12, 30, 23, 30),
            )
        )

    def test_schedule_page_exposes_overnight_end_datetime(self):
        """The live board gives the watcher a real end instant, not just HH:MM."""

        user = User.objects.create_user(
            username="nightowl",
            password="test-pass-123",
        )
        self.client.login(username="nightowl", password="test-pass-123")

        scheduled = date(2026, 12, 30)
        DaySchedule.objects.create(
            user=user,
            date=scheduled,
            start_time=time(23, 0),
            day_started=True,
        )
        Quest.objects.create(
            user=user,
            title="Late raid",
            scheduled_date=scheduled,
            duration_minutes=120,
        )

        response = self.client.get(
            reverse(
                "today_schedule_dated",
                args=[scheduled.year, scheduled.month, scheduled.day],
            )
        )

        self.assertContains(response, 'data-end-time="01:00"')
        self.assertContains(response, 'data-start-time="23:00"')
        self.assertContains(response, 'data-scheduled-date="2026-12-30"')
        # 01:00 on 31 Dec in Johannesburg is 2026-12-31T01:00:00+02:00
        self.assertContains(response, "2026-12-31T01:00:00+02:00")
