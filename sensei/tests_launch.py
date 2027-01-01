"""Launch-blocker tests: cache isolation, IP trust, Groq budget, no network."""

import json
import os
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from quests.models import Quest
from sensei.anonymous import client_ip
from sensei.budget import (
    estimate_tokens,
    groq_calls_today,
    groq_is_paused,
    pause_groq,
)
from sensei.client import call_groq, groq_api_key
from sensei.models import GoalJudgment, GroqCallLog, GroqMinuteBudget
from sensei.receptionist import get_cached_faq, set_cached_faq
from sensei.services import SenseiValidationError, chat_with_sensei, judge_target
from sensei.unlocks import grant_full_unlock


class GroqKeyAndNetworkTests(TestCase):
    """Empty GROQ_API_KEY stays empty; tests never need a live Groq call."""

    def test_explicit_empty_setting_does_not_fall_back_to_environ(self):
        with override_settings(GROQ_API_KEY=""):
            with patch.dict(os.environ, {"GROQ_API_KEY": "live-key-should-not-be-used"}):
                self.assertEqual(groq_api_key(), "")

    def test_unmocked_urlopen_is_blocked(self):
        with override_settings(GROQ_API_KEY="test-key"):
            with self.assertRaises(RuntimeError):
                call_groq([{"role": "user", "content": "Hello"}], max_tokens=20)


@override_settings(GROQ_API_KEY="test-key")
class SignedInCacheIsolationTests(TestCase):
    """Two signed-in hunters asking the same question get independent replies."""

    def setUp(self):
        cache.clear()
        self.alice = User.objects.create_user("alice", password="test-pass-123")
        self.bob = User.objects.create_user("bob", password="test-pass-123")
        grant_full_unlock(self.alice)
        grant_full_unlock(self.bob)

    def test_same_question_does_not_leak_across_users(self):
        def fake_complete(user, messages, user_text="", kind="chat"):
            marker = "ALICE-SECRET" if user.username == "alice" else "BOB-SECRET"
            return json.dumps(
                {
                    "reply": f"{marker} personal counsel for {user.username}.",
                    "proposed_actions": [
                        {
                            "type": "create_quest",
                            "title": f"{marker} quest",
                            "duration_minutes": 20,
                            "category": "essential",
                        }
                    ],
                    "judgment_verdict": None,
                    "confidence": 0.8,
                    "reason": "personal",
                }
            )

        question = "How should I train today?"
        with patch("sensei.services.complete", side_effect=fake_complete):
            first = chat_with_sensei(self.alice, question)
            second = chat_with_sensei(self.bob, question)

        self.assertIn("ALICE-SECRET", first["reply"])
        self.assertIn("BOB-SECRET", second["reply"])
        self.assertNotIn("ALICE-SECRET", second["reply"])
        self.assertNotEqual(first["reply"], second["reply"])
        self.assertEqual(first["proposed_actions"][0]["title"], "ALICE-SECRET quest")
        self.assertEqual(second["proposed_actions"][0]["title"], "BOB-SECRET quest")
        self.assertIsNone(get_cached_faq("signed_in", question))

    def test_cached_payload_never_keeps_proposed_actions(self):
        set_cached_faq(
            "anonymous",
            "What is this app?",
            {
                "reply": "A cultivation mechanism.",
                "proposed_actions": [{"type": "create_quest", "title": "Leak"}],
                "judgment_verdict": None,
                "confidence": 0.9,
                "reason": "faq",
            },
        )
        cached = get_cached_faq("anonymous", "What is this app?")
        self.assertEqual(cached["proposed_actions"], [])


class ClientIpTrustTests(TestCase):
    """X-Forwarded-For first hop is ignored unless a trusted proxy is configured."""

    def setUp(self):
        self.factory = RequestFactory()

    def test_spoofed_forwarded_for_is_ignored_by_default(self):
        request = self.factory.get("/")
        request.META["REMOTE_ADDR"] = "10.0.0.8"
        request.META["HTTP_X_FORWARDED_FOR"] = "1.2.3.4, 10.0.0.8"
        with override_settings(DJANGO_TRUSTED_PROXY=False):
            self.assertEqual(client_ip(request), "10.0.0.8")

    def test_trusted_proxy_uses_last_forwarded_hop(self):
        request = self.factory.get("/")
        request.META["REMOTE_ADDR"] = "10.0.0.8"
        request.META["HTTP_X_FORWARDED_FOR"] = "1.2.3.4, 203.0.113.9"
        with override_settings(DJANGO_TRUSTED_PROXY=True):
            self.assertEqual(client_ip(request), "203.0.113.9")

    def test_trusted_proxy_prefers_x_real_ip(self):
        request = self.factory.get("/")
        request.META["REMOTE_ADDR"] = "10.0.0.8"
        request.META["HTTP_X_REAL_IP"] = "198.51.100.7"
        request.META["HTTP_X_FORWARDED_FOR"] = "1.2.3.4, 203.0.113.9"
        with override_settings(DJANGO_TRUSTED_PROXY=True):
            self.assertEqual(client_ip(request), "198.51.100.7")


@override_settings(GROQ_API_KEY="")
class JudgeOnceAndBudgetTests(TestCase):
    """Judge rewards once per quest per day; Groq budget falls back in character."""

    def setUp(self):
        self.user = User.objects.create_user("budgetuser", password="test-pass-123")
        grant_full_unlock(self.user)
        self.quest = Quest.objects.create(
            user=self.user,
            title="Deep work block",
            scheduled_date=timezone.localdate(),
        )

    def test_second_judgment_same_quest_same_day_is_rejected(self):
        first = judge_target(
            self.user,
            "I completed the deep work block and finished every subtask with notes.",
            quest_id=self.quest.id,
        )
        self.assertEqual(first["verdict"], "pass")
        self.user.profile.refresh_from_db()
        points = self.user.profile.points
        with self.assertRaises(SenseiValidationError):
            judge_target(
                self.user,
                "I completed the deep work block and finished every subtask with notes.",
                quest_id=self.quest.id,
            )
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.points, points)
        self.assertEqual(GoalJudgment.objects.filter(quest=self.quest).count(), 1)

    def test_token_estimate_uses_chars_over_four_plus_max_tokens(self):
        messages = [{"role": "user", "content": "abcd" * 10}]
        self.assertEqual(estimate_tokens(messages, max_tokens=50), 10 + 50)

    @override_settings(GROQ_API_KEY="test-key", SENSEI_DAILY_GROQ_LIMIT=0)
    def test_daily_groq_cap_uses_fallback_without_calling_groq(self):
        with patch("sensei.client._post_groq") as mocked:
            with self.assertRaises(RuntimeError):
                call_groq(
                    [{"role": "user", "content": "Hello"}],
                    max_tokens=20,
                    user=self.user,
                    kind="chat",
                )
        mocked.assert_not_called()
        self.assertEqual(groq_calls_today(self.user), 0)

    @override_settings(GROQ_API_KEY="test-key", SENSEI_GROQ_TOKENS_PER_MINUTE=10)
    def test_minute_token_budget_skips_groq(self):
        GroqMinuteBudget.objects.all().delete()
        with patch("sensei.client._post_groq") as mocked:
            with self.assertRaises(RuntimeError):
                call_groq(
                    [{"role": "user", "content": "Hello hunter, this prompt is long enough."}],
                    max_tokens=20,
                    user=self.user,
                    kind="chat",
                )
        mocked.assert_not_called()

    @override_settings(GROQ_API_KEY="test-key")
    def test_pause_after_429_blocks_later_calls(self):
        pause_groq(30)
        self.assertTrue(groq_is_paused())
        with patch("sensei.client._post_groq") as mocked:
            with self.assertRaises(RuntimeError):
                call_groq(
                    [{"role": "user", "content": "Hello"}],
                    max_tokens=20,
                    user=self.user,
                    kind="chat",
                )
        mocked.assert_not_called()
        self.assertEqual(GroqCallLog.objects.filter(user=self.user).count(), 0)


class RateLimitFormTests(TestCase):
    """Login, signup, support, and waitlist posts stop after the configured cap."""

    def test_login_rate_limit_returns_friendly_page(self):
        User.objects.create_user("limited", password="test-pass-123")
        with override_settings(RATE_LIMIT_LOGIN_IP=2, RATE_LIMIT_LOGIN_USERNAME=50):
            for _ in range(2):
                self.client.post(
                    reverse("login"),
                    {"username": "limited", "password": "wrong-password"},
                )
            blocked = self.client.post(
                reverse("login"),
                {"username": "limited", "password": "wrong-password"},
            )
        self.assertEqual(blocked.status_code, 429)
        self.assertContains(blocked, "cooling down", status_code=429)

    def test_signup_rate_limit(self):
        with override_settings(RATE_LIMIT_SIGNUP_IP=1):
            first = self.client.post(
                reverse("signup"),
                {
                    "username": "onehunter",
                    "email": "one@example.com",
                    "password1": "Complex-pass-123",
                    "password2": "Complex-pass-123",
                    "consent": "on",
                },
            )
            self.assertEqual(first.status_code, 302)
            self.client.logout()
            blocked = self.client.post(
                reverse("signup"),
                {
                    "username": "twohunter",
                    "email": "two@example.com",
                    "password1": "Complex-pass-123",
                    "password2": "Complex-pass-123",
                    "consent": "on",
                },
            )
        self.assertEqual(blocked.status_code, 429)

    def test_support_and_waitlist_rate_limits(self):
        with override_settings(RATE_LIMIT_SUPPORT_IP=1, RATE_LIMIT_WAITLIST_IP=1):
            first_support = self.client.post(
                reverse("sensei_support_submit"),
                {"topic": "bug", "message": "Today did not load."},
            )
            self.assertEqual(first_support.status_code, 302)
            blocked_support = self.client.post(
                reverse("sensei_support_submit"),
                {"topic": "bug", "message": "Still broken."},
            )
            self.assertEqual(blocked_support.status_code, 429)

            first_wait = self.client.post(
                reverse("sensei_waitlist_submit"),
                {
                    "first_name": "Lebo",
                    "email": "lebo@example.com",
                    "consent": "1",
                },
            )
            self.assertEqual(first_wait.status_code, 302)
            blocked_wait = self.client.post(
                reverse("sensei_waitlist_submit"),
                {
                    "first_name": "Lebo",
                    "email": "other@example.com",
                    "consent": "1",
                },
            )
            self.assertEqual(blocked_wait.status_code, 429)

    def test_password_reset_rate_limit(self):
        with override_settings(RATE_LIMIT_RESET_IP=1):
            first = self.client.post(
                reverse("password_reset"),
                {"email": "nobody@example.com"},
            )
            self.assertIn(first.status_code, {200, 302})
            blocked = self.client.post(
                reverse("password_reset"),
                {"email": "nobody@example.com"},
            )
        self.assertEqual(blocked.status_code, 429)

    def test_admin_login_rate_limit(self):
        with override_settings(RATE_LIMIT_LOGIN_IP=1, RATE_LIMIT_LOGIN_USERNAME=50):
            self.client.post(
                "/admin/login/",
                {"username": "nobody", "password": "wrong"},
            )
            blocked = self.client.post(
                "/admin/login/",
                {"username": "nobody", "password": "wrong"},
            )
        self.assertEqual(blocked.status_code, 429)
