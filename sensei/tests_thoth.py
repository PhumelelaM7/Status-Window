"""Tests for Audience with Thoth after a goal is completed."""

import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from goals.models import Goal
from quests.models import Quest
from sensei.models import GoalJudgment, RestrictionState, ThothAudience
from sensei.persona import PERSONA_VERSION, THOTH_PERSONA_VERSION, build_system_prompt
from sensei.services import activate_restriction, get_active_restriction
from sensei.thoth import (
    THOTH_XP_BASE,
    fallback_verdict,
    grant_audience,
    thoth_xp_for,
)
from sensei.unlocks import grant_full_unlock


def make_goal(user, title="Run 5km without stopping"):
    return Goal.objects.create(
        user=user,
        title=title,
        why_it_matters="Build the habit",
        success_definition="Finish without walking",
    )


@override_settings(GROQ_API_KEY="")
class ThothAudienceFlowTests(TestCase):
    """Completing a goal opens one cached audience with a deterministic decree."""

    def setUp(self):
        self.user = User.objects.create_user("thothhunter", password="test-pass-123")
        self.other = User.objects.create_user("otherhunter", password="test-pass-123")
        grant_full_unlock(self.user)
        grant_full_unlock(self.other)
        self.client.login(username="thothhunter", password="test-pass-123")
        self.goal = make_goal(self.user)
        Quest.objects.create(
            user=self.user,
            title="Easy 5km",
            goal=self.goal,
            scheduled_date=timezone.localdate(),
            is_completed=True,
        )
        Quest.objects.create(
            user=self.user,
            title="Missed stretch",
            goal=self.goal,
            scheduled_date=timezone.localdate(),
            is_completed=False,
            is_failed=True,
        )
        # Goal reports need 70% of linked quests done. Two extra kept
        # quests lift 1/2 to 3/4 without dropping the missed stretch.
        Quest.objects.create(
            user=self.user,
            title="Hill repeats",
            goal=self.goal,
            scheduled_date=timezone.localdate(),
            is_completed=True,
        )
        Quest.objects.create(
            user=self.user,
            title="Cooldown walk",
            goal=self.goal,
            scheduled_date=timezone.localdate(),
            is_completed=True,
        )

    def age_goal(self, goal):
        Goal.objects.filter(id=goal.id).update(
            created_at=timezone.now() - timedelta(hours=25)
        )
        goal.refresh_from_db()

    def complete_goal(self, goal=None):
        goal = goal or self.goal
        self.age_goal(goal)
        return self.client.post(
            reverse("report_goal_complete", args=[goal.id]),
            {
                "text": (
                    "I ran 5 kilometres without stopping on the river path, "
                    "finished in 32 minutes, and logged the split times in my notes. "
                    "The success definition was to finish without walking."
                ),
                "proof_url": "https://example.com/run-5km",
            },
        )

    def test_completing_a_goal_creates_exactly_one_audience(self):
        response = self.complete_goal()
        self.assertEqual(ThothAudience.objects.filter(user=self.user).count(), 1)
        audience = ThothAudience.objects.get(goal=self.goal)
        self.assertRedirects(
            response, reverse("thoth_audience", args=[audience.id])
        )
        self.assertEqual(audience.persona_version, THOTH_PERSONA_VERSION)
        self.assertEqual(audience.quests_kept, 3)
        self.assertEqual(audience.quests_missed, 1)
        self.assertFalse(audience.seen)
        page = self.client.get(reverse("thoth_audience", args=[audience.id]))
        self.assertContains(page, "[ AUDIENCE WITH THOTH ]")
        self.assertContains(page, "Your goal is complete. My master will see you now.")
        self.assertContains(page, "[ DECREE ]")
        self.assertContains(page, "[ ACCEPT THE DECREE ]")
        self.assertContains(page, "View Hall of Thoth")
        self.assertContains(page, "thoth-portrait.jpg")
        self.assertNotContains(page, "—")

    def test_toggle_again_does_not_create_a_second_audience_or_xp(self):
        self.complete_goal()
        audience = ThothAudience.objects.get(goal=self.goal)
        self.client.post(reverse("thoth_accept", args=[audience.id]))
        self.user.profile.refresh_from_db()
        xp_after_first = self.user.profile.xp
        undo = self.client.post(reverse("toggle_goal_complete", args=[self.goal.id]))
        self.assertRedirects(undo, reverse("goal_detail", args=[self.goal.id]))
        again = self.complete_goal()
        self.assertEqual(ThothAudience.objects.filter(goal=self.goal).count(), 1)
        audience.refresh_from_db()
        self.assertEqual(audience.xp_awarded, thoth_xp_for(3))
        self.assertRedirects(again, reverse("goal_detail", args=[self.goal.id]))
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.xp, xp_after_first)

    def test_verdict_is_cached_and_groq_is_called_once(self):
        groq_payload = json.dumps({
            "verdict": "I have weighed your days. The record holds. Rise, hunter."
        })
        with override_settings(GROQ_API_KEY="test-key"):
            with patch("sensei.client.call_groq", return_value=groq_payload) as mocked:
                self.complete_goal()
                audience = ThothAudience.objects.get(goal=self.goal)
                # One Groq call for Mitoshi's report judgment, one for Thoth.
                self.assertEqual(mocked.call_count, 2)
                self.client.get(reverse("thoth_audience", args=[audience.id]))
                self.client.get(reverse("thoth_audience", args=[audience.id]))
                self.assertEqual(mocked.call_count, 2)
        audience.refresh_from_db()
        self.assertIn("The record holds", audience.verdict)

    def test_fallback_when_groq_errors(self):
        with override_settings(GROQ_API_KEY="test-key"):
            with patch("sensei.client.call_groq", side_effect=RuntimeError("down")):
                self.complete_goal()
        audience = ThothAudience.objects.get(goal=self.goal)
        self.assertIn("weighed", audience.verdict.lower())
        self.assertIn("Rise, hunter.", audience.verdict)
        self.assertNotIn("—", audience.verdict)

    def test_xp_awarded_via_progress_service(self):
        start_xp = self.user.profile.xp
        self.complete_goal()
        self.user.profile.refresh_from_db()
        audience = ThothAudience.objects.get(goal=self.goal)
        expected_bonus = thoth_xp_for(3)
        self.assertEqual(expected_bonus, THOTH_XP_BASE + 30)
        self.assertEqual(audience.xp_awarded, expected_bonus)
        self.assertEqual(self.user.profile.xp, start_xp + 50 + 15 + expected_bonus)
        self.assertEqual(audience.xp_line(), f"+{expected_bonus} XP")

    def test_frozen_xp_lifts_penalty_instead_of_awarding_xp(self):
        activate_restriction(self.user, reason="Failed judgment.")
        self.assertTrue(get_active_restriction(self.user))
        start_xp = self.user.profile.xp
        self.complete_goal()
        audience = ThothAudience.objects.get(goal=self.goal)
        self.user.profile.refresh_from_db()
        self.assertTrue(audience.penalty_lifted)
        self.assertEqual(audience.xp_awarded, 0)
        self.assertEqual(audience.xp_line(), "Penalty Zone lifted")
        self.assertEqual(self.user.profile.xp, start_xp)
        self.assertIsNone(get_active_restriction(self.user))
        page = self.client.get(reverse("thoth_audience", args=[audience.id]))
        self.assertContains(page, "Penalty Zone lifted")

    def test_rank_uses_existing_level_floors(self):
        self.user.profile.xp = 300
        self.user.profile.sync_level_and_rank()
        self.user.profile.save()
        self.complete_goal()
        audience = ThothAudience.objects.get(goal=self.goal)
        self.user.profile.refresh_from_db()
        self.assertEqual(audience.rank_before, "E")
        self.assertEqual(audience.rank_after, self.user.profile.rank)
        self.assertEqual(self.user.profile.rank, "D")
        self.assertEqual(audience.rank_line(), "Rank: E to D")

    def test_rank_holds_when_ladder_does_not_move(self):
        self.complete_goal()
        audience = ThothAudience.objects.get(goal=self.goal)
        if audience.rank_before == audience.rank_after:
            self.assertEqual(
                audience.rank_line(),
                f"Rank: {audience.rank_before} (holds)",
            )

    def test_audience_page_is_owner_only(self):
        self.complete_goal()
        audience = ThothAudience.objects.get(goal=self.goal)
        self.client.logout()
        self.client.login(username="otherhunter", password="test-pass-123")
        stolen = self.client.get(reverse("thoth_audience", args=[audience.id]))
        self.assertEqual(stolen.status_code, 404)
        accept = self.client.post(reverse("thoth_accept", args=[audience.id]))
        self.assertEqual(accept.status_code, 404)

    def test_accept_marks_seen_and_returns_to_sensei(self):
        self.complete_goal()
        audience = ThothAudience.objects.get(goal=self.goal)
        response = self.client.post(reverse("thoth_accept", args=[audience.id]))
        self.assertRedirects(response, reverse("sensei_hud"))
        audience.refresh_from_db()
        self.assertTrue(audience.seen)
        hud = self.client.get(reverse("sensei_hud"))
        self.assertContains(hud, "View Hall of Thoth")

    def test_hall_lists_audiences_after_first_one(self):
        profile = self.client.get(reverse("profile"))
        self.assertNotContains(profile, "View Hall of Thoth")
        self.complete_goal()
        audience = ThothAudience.objects.get(goal=self.goal)
        self.client.post(reverse("thoth_accept", args=[audience.id]))
        hall = self.client.get(reverse("thoth_hall"))
        self.assertEqual(hall.status_code, 200)
        self.assertContains(hall, "[ HALL OF THOTH ]")
        self.assertContains(hall, self.goal.title)
        self.assertContains(hall, audience.title_granted)
        self.assertContains(hall, audience.xp_line())
        status = self.client.get(reverse("profile"))
        self.assertContains(status, audience.title_granted)
        self.assertContains(status, "View Hall of Thoth")

    def test_pending_audience_redirects_on_next_page_load(self):
        audience, _created = grant_audience(self.user, self.goal)
        response = self.client.get(reverse("profile"))
        self.assertRedirects(
            response, reverse("thoth_audience", args=[audience.id])
        )

    def test_persona_contains_master_relationship(self):
        self.assertEqual(PERSONA_VERSION, "mitoshi-v5")
        prompt = build_system_prompt("signed_in", unlock_step=4)
        self.assertIn("Thoth", prompt)
        self.assertIn("master", prompt.lower())
        self.assertIn("Only Thoth lifts the Penalty Zone early", prompt)
        self.assertIn("titles and rank", prompt.lower())
        self.assertIn("guard the door", prompt.lower())

    def test_unlinked_quests_use_the_goal_period(self):
        lone = make_goal(self.user, title="Write the dawn notes")
        Quest.objects.create(
            user=self.user,
            title="Period kept",
            scheduled_date=timezone.localdate(),
            is_completed=True,
        )
        Quest.objects.create(
            user=self.user,
            title="Period missed",
            scheduled_date=timezone.localdate(),
            is_completed=False,
        )
        grant_audience(self.user, lone)
        audience = ThothAudience.objects.get(goal=lone)
        self.assertGreaterEqual(audience.quests_kept, 1)
        self.assertGreaterEqual(audience.quests_missed, 1)

    def test_fallback_verdict_uses_real_counts(self):
        text = fallback_verdict({
            "goal_title": "Run 5km without stopping",
            "days_taken": 3,
            "quests_kept": 4,
            "quests_missed": 1,
        })
        self.assertIn("3 days", text)
        self.assertIn("4 quests kept", text)
        self.assertIn("1 quest broken", text)
        self.assertNotIn("—", text)


class ThothJudgmentCountTests(TestCase):
    """Judgment counts feed the cached stats used for the title pick."""

    def setUp(self):
        self.user = User.objects.create_user("judgecount", password="test-pass-123")
        self.goal = make_goal(self.user)

    def test_grant_stores_judgment_period_without_crashing(self):
        GoalJudgment.objects.create(
            user=self.user,
            goal=self.goal,
            reflection_text="I completed the work and finished every subtask with notes.",
            verdict=GoalJudgment.VERDICT_PASS,
        )
        audience, created = grant_audience(self.user, self.goal)
        self.assertTrue(created)
        self.assertTrue(audience.title_granted)
        again, created_again = grant_audience(self.user, self.goal)
        self.assertFalse(created_again)
        self.assertEqual(again.id, audience.id)
