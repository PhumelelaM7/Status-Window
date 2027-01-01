"""Unit and integration tests for Mitoshi Sensei."""

import json
import urllib.error
from datetime import timedelta
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import level_for_xp, rank_for_level
from goals.models import Goal
from quests.models import Quest
from sensei.client import call_groq, complete, fallback_payload, turns_remaining
from sensei.models import GoalJudgment, RestrictionState, SenseiMessage
from sensei.unlocks import grant_full_unlock
from sensei.services import (
    SenseiValidationError,
    award_progress,
    chat_with_sensei,
    get_active_restriction,
    judge_target,
    parse_sensei_json,
    rank_progress_frozen,
)


@override_settings(GROQ_API_KEY="", SENSEI_DAILY_TURN_LIMIT=15)
class SenseiClientFallbackTests(TestCase):
    """Groq client stays deterministic when the key is missing or the API fails."""

    def setUp(self):
        self.user = User.objects.create_user("hunter", password="test-pass-123")

    def test_missing_key_returns_in_character_fallback_json(self):
        raw = complete(
            self.user,
            [{"role": "user", "content": "What should I do next?"}],
            user_text="What should I do next?",
            kind="chat",
        )
        data = json.loads(raw)
        self.assertIn("hunter", data["reply"].lower())
        self.assertIsNone(data["judgment_verdict"])
        self.assertEqual(data["proposed_actions"], [])

    def test_http_error_falls_back_without_raising(self):
        error = urllib.error.HTTPError(
            "https://api.groq.com/openai/v1/chat/completions",
            429,
            "rate limited",
            hdrs=None,
            fp=BytesIO(b""),
        )
        with override_settings(GROQ_API_KEY="test-key"):
            with patch("sensei.client.call_groq", side_effect=error):
                raw = complete(
                    self.user,
                    [{"role": "user", "content": "Hello"}],
                    user_text="Hello",
                    kind="chat",
                )
        data = json.loads(raw)
        self.assertIn("reply", data)
        self.assertIn("rate-limited", data["reason"])

    def test_call_groq_sends_user_agent_and_authorization(self):
        body = json.dumps({
            "choices": [{"message": {"content": '{"reply": "Stand."}'}}],
        }).encode("utf-8")

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return body

        captured = {}

        def fake_urlopen(request, timeout=None):
            captured["request"] = request
            captured["timeout"] = timeout
            return FakeResponse()

        with override_settings(GROQ_API_KEY="test-key"):
            with patch("sensei.client.urllib.request.urlopen", side_effect=fake_urlopen):
                content = call_groq([{"role": "user", "content": "Hello"}])

        self.assertEqual(content, '{"reply": "Stand."}')
        request = captured["request"]
        user_agent = request.get_header("User-agent")
        self.assertTrue(user_agent)
        self.assertFalse(user_agent.startswith("Python-urllib/"))
        self.assertEqual(request.get_header("Authorization"), "Bearer test-key")

    def test_http_403_returns_busy_fallback_and_logs_warning(self):
        error = urllib.error.HTTPError(
            "https://api.groq.com/openai/v1/chat/completions",
            403,
            "Forbidden",
            hdrs=None,
            fp=BytesIO(b"error code: 1010"),
        )
        with override_settings(GROQ_API_KEY="test-key"):
            with patch("sensei.client.urllib.request.urlopen", side_effect=error):
                with self.assertLogs("sensei.client", level="WARNING") as captured:
                    raw = complete(
                        self.user,
                        [{"role": "user", "content": "Hello"}],
                        user_text="Hello",
                        kind="chat",
                    )
        data = json.loads(raw)
        self.assertEqual(
            data["reply"],
            "The desk is busy, hunter. Try again in a minute.",
        )
        joined = "\n".join(captured.output)
        self.assertIn("HTTPError", joined)
        self.assertIn("403", joined)
        self.assertNotIn("test-key", joined)
        self.assertNotIn("Hello", joined)

    def test_fallback_judgment_fails_thin_proof_and_passes_detailed_proof(self):
        fail = fallback_payload(kind="judge", user_text="nope")
        self.assertEqual(fail["judgment_verdict"], "fail")
        passed = fallback_payload(
            kind="judge",
            user_text="I completed the deep work block and finished every subtask with notes.",
        )
        self.assertEqual(passed["judgment_verdict"], "pass")


class SenseiJsonValidationTests(TestCase):
    """LLM JSON is parsed strictly and never trusted as a mutation."""

    def test_parse_accepts_strict_payload(self):
        payload = parse_sensei_json({
            "reply": "Stand.",
            "proposed_actions": [],
            "judgment_verdict": None,
            "confidence": 0.4,
            "reason": "ok",
        })
        self.assertEqual(payload["reply"], "Stand.")
        self.assertIsNone(payload["judgment_verdict"])

    def test_parse_rejects_invalid_json_and_unknown_actions(self):
        with self.assertRaises(SenseiValidationError):
            parse_sensei_json("not-json")
        with self.assertRaises(SenseiValidationError):
            parse_sensei_json({
                "reply": "Do it.",
                "proposed_actions": [{"type": "drop_table"}],
                "judgment_verdict": None,
                "confidence": 1,
                "reason": "no",
            })
        with self.assertRaises(SenseiValidationError):
            parse_sensei_json({
                "reply": "Hmm.",
                "proposed_actions": [],
                "judgment_verdict": "maybe",
                "confidence": 0.2,
                "reason": "bad",
            })


@override_settings(GROQ_API_KEY="", SENSEI_DAILY_TURN_LIMIT=2)
class SenseiChatCapTests(TestCase):
    """Daily turn cap is enforced per user."""

    def setUp(self):
        self.user = User.objects.create_user("capuser", password="test-pass-123")
        self.other = User.objects.create_user("othercap", password="test-pass-123")
        self.client.login(username="capuser", password="test-pass-123")

    def test_third_chat_is_capped_and_does_not_store_another_turn(self):
        chat_with_sensei(self.user, "First counsel please.")
        chat_with_sensei(self.user, "Second counsel please.")
        self.assertEqual(turns_remaining(self.user), 0)
        result = chat_with_sensei(self.user, "Third counsel please.")
        self.assertTrue(result["capped"])
        self.assertEqual(
            SenseiMessage.objects.filter(
                user=self.user, role=SenseiMessage.ROLE_USER
            ).count(),
            2,
        )
        self.assertEqual(turns_remaining(self.other), 2)

    def test_chat_json_endpoint_returns_reply_and_turns(self):
        response = self.client.post(
            reverse("sensei_chat"),
            data=json.dumps({"message": "Guide me."}),
            content_type="application/json",
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("reply", data)
        self.assertIn("turns_remaining", data)
        self.assertIn("proposed_actions", data)
        self.assertEqual(data["turns_remaining"], 1)

    def test_form_post_chat_redirects_to_hud(self):
        response = self.client.post(
            reverse("sensei_chat"),
            {"message": "Form counsel."},
        )
        self.assertRedirects(response, reverse("sensei_hud"))
        self.assertTrue(
            SenseiMessage.objects.filter(user=self.user, role="user").exists()
        )


@override_settings(GROQ_API_KEY="")
class SenseiJudgmentFlowTests(TestCase):
    """Judgment awards XP on pass and opens a recoverable Penalty Zone on fail."""

    def setUp(self):
        self.user = User.objects.create_user("judgeuser", password="test-pass-123")
        self.other = User.objects.create_user("otherjudge", password="test-pass-123")
        self.client.login(username="judgeuser", password="test-pass-123")
        self.quest = Quest.objects.create(
            user=self.user,
            title="Deep work block",
            scheduled_date=timezone.localdate(),
        )
        self.goal = Goal.objects.create(
            user=self.user,
            title="Ship Sensei",
            why_it_matters="Need the coach",
            success_definition="Phase 1 live",
        )

    def test_pass_awards_points_and_xp(self):
        result = judge_target(
            self.user,
            "I completed the deep work block and finished every subtask with notes.",
            quest_id=self.quest.id,
        )
        self.assertEqual(result["verdict"], "pass")
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.points, 20)
        self.assertEqual(self.user.profile.xp, 25)
        self.assertEqual(GoalJudgment.objects.filter(user=self.user).count(), 1)
        self.assertIsNone(get_active_restriction(self.user))

    def test_partial_awards_smaller_rewards(self):
        result = judge_target(
            self.user,
            "I started the work and made some notes.",
            goal_id=self.goal.id,
        )
        self.assertEqual(result["verdict"], "partial")
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.points, 10)
        self.assertEqual(self.user.profile.xp, 10)

    def test_fail_activates_penalty_zone_and_recovery_clears_it(self):
        result = judge_target(self.user, "skipped", quest_id=self.quest.id)
        self.assertEqual(result["verdict"], "fail")
        restriction = get_active_restriction(self.user)
        self.assertIsNotNone(restriction)
        self.assertTrue(restriction.recovery_quest_title)
        self.assertIn("rank_progress", restriction.locked_features)
        self.assertTrue(rank_progress_frozen(self.user))

        hud = self.client.get(reverse("sensei_hud"))
        self.assertContains(hud, "[ PENALTY ZONE ]")
        self.assertContains(hud, restriction.recovery_quest_title)
        self.assertContains(hud, "mitoshi-portrait.jpg")

        today = self.client.get(reverse("today_schedule"))
        self.assertContains(today, "[ PENALTY ZONE ]")

        recover = self.client.post(
            reverse("sensei_recover"), {"proof_text": "Reset done."}
        )
        self.assertRedirects(recover, reverse("sensei_hud"))
        self.assertIsNone(get_active_restriction(self.user))
        restriction.refresh_from_db()
        self.assertTrue(restriction.recovery_quest_completed)
        self.assertFalse(restriction.is_active)

    def test_cannot_judge_another_users_quest(self):
        foreign = Quest.objects.create(
            user=self.other,
            title="Secret quest",
            scheduled_date=timezone.localdate(),
        )
        with self.assertRaises(SenseiValidationError):
            judge_target(
                self.user,
                "I completed the deep work block and finished every subtask with notes.",
                quest_id=foreign.id,
            )

    def test_expired_restriction_clears_itself(self):
        restriction = RestrictionState.objects.create(
            user=self.user,
            is_active=True,
            penalty_tier=1,
            locked_features=["rank_progress"],
            reason="Timed out path",
            expires_at=timezone.now() - timedelta(minutes=1),
            recovery_quest_title="Recovery Quest: 20-minute focused reset",
        )
        self.assertIsNone(get_active_restriction(self.user))
        restriction.refresh_from_db()
        self.assertFalse(restriction.is_active)


@override_settings(GROQ_API_KEY="")
class SenseiProgressionTests(TestCase):
    """XP, level, and rank move together unless rank_progress is frozen."""

    def setUp(self):
        self.user = User.objects.create_user("rankuser", password="test-pass-123")
        self.client.login(username="rankuser", password="test-pass-123")
        grant_full_unlock(self.user)

    def test_level_and_rank_formulas(self):
        self.assertEqual(level_for_xp(0), 1)
        self.assertEqual(level_for_xp(100), 2)
        self.assertEqual(rank_for_level(1), "E")
        self.assertEqual(rank_for_level(5), "D")
        self.assertEqual(rank_for_level(10), "C")
        self.assertEqual(rank_for_level(50), "S")

    def test_award_progress_updates_level(self):
        award_progress(self.user, points=0, xp=100)
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.xp, 100)
        self.assertEqual(self.user.profile.level, 2)
        self.assertEqual(self.user.profile.rank, "E")

    def test_rank_progress_freezes_during_penalty_zone(self):
        RestrictionState.objects.create(
            user=self.user,
            is_active=True,
            penalty_tier=1,
            locked_features=["rank_progress"],
            reason="Freeze test",
            expires_at=timezone.now() + timedelta(hours=24),
            recovery_quest_title="Recovery Quest: 20-minute focused reset",
        )
        award_progress(self.user, points=5, xp=40)
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.points, 5)
        self.assertEqual(self.user.profile.xp, 0)
        self.assertEqual(self.user.profile.level, 1)
        self.assertEqual(self.user.profile.rank, "E")

    def test_status_endpoint_and_profile_show_rank(self):
        self.user.profile.xp = 400
        self.user.profile.sync_level_and_rank()
        self.user.profile.save()
        status = self.client.get(reverse("sensei_status"))
        self.assertEqual(status.status_code, 200)
        data = status.json()
        self.assertEqual(data["xp"], 400)
        self.assertEqual(data["level"], 5)
        self.assertEqual(data["rank"], "D")
        self.assertEqual(data["turns_remaining"], 15)

        profile = self.client.get(reverse("profile"))
        self.assertContains(profile, "RANK")
        self.assertContains(profile, "LEVEL")
        self.assertContains(profile, "XP")
        self.assertContains(profile, "D")

    def test_hud_requires_login_and_shows_nav(self):
        self.client.logout()
        response = self.client.get(reverse("sensei_hud"))
        self.assertEqual(response.status_code, 302)
        self.client.login(username="rankuser", password="test-pass-123")
        hud = self.client.get(reverse("sensei_hud"))
        self.assertContains(hud, "[ MITOSHI SENSEI ]")
        self.assertContains(hud, "mitoshi-portrait.jpg")
        self.assertContains(hud, reverse("sensei_hud"))

    def test_confirm_action_creates_quest_only_after_validation(self):
        result = chat_with_sensei(
            self.user,
            "",
            confirm_action={
                "type": "create_quest",
                "title": "Sensei drill",
                "duration_minutes": 25,
                "category": "essential",
            },
        )
        self.assertEqual(result["applied_action"]["title"], "Sensei drill")
        self.assertTrue(
            Quest.objects.filter(user=self.user, title="Sensei drill").exists()
        )

    def test_sliding_window_and_retention_helpers(self):
        for index in range(15):
            SenseiMessage.objects.create(
                user=self.user,
                role=SenseiMessage.ROLE_USER,
                content=f"msg {index}",
            )
        window = SenseiMessage.sliding_window(self.user, limit=12)
        self.assertEqual(len(window), 12)
        self.assertEqual(window[0].content, "msg 3")
        old = SenseiMessage.objects.create(
            user=self.user,
            role=SenseiMessage.ROLE_SYSTEM,
            content="ancient",
        )
        SenseiMessage.objects.filter(id=old.id).update(
            created_at=timezone.now() - timedelta(days=91)
        )
        deleted = SenseiMessage.purge_expired()
        self.assertGreaterEqual(deleted, 1)
        self.assertFalse(SenseiMessage.objects.filter(id=old.id).exists())
