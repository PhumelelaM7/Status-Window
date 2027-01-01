"""Tests for Mitoshi front-desk skills, intake, waitlist, and purge."""

import json
import urllib.error
from datetime import timedelta
from io import BytesIO, StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from quests.models import Quest
from sensei.guardrails import (
    SELF_HARM_REPLY,
    apply_output_guardrails,
    sanitize_reply_links,
)
from sensei.knowledge import links_for_mode
from sensei.models import (
    OnboardingProfile,
    SenseiMessage,
    SupportTicket,
    WaitlistSignup,
)
from sensei.plan import build_starter_plan, deterministic_quit_line
from sensei.services import chat_with_sensei
from sensei.templatetags.sensei_extras import render_mitoshi_reply


class LinkGuardrailTests(TestCase):
    """Unknown links become plain text; allowlisted links survive."""

    def test_strips_links_not_on_the_allowlist(self):
        allowed = links_for_mode("anonymous")
        cleaned = sanitize_reply_links(
            "See [Docs](https://evil.example/phish) and [Register](/accounts/signup/).",
            allowed,
        )
        self.assertNotIn("https://evil.example/phish", cleaned)
        self.assertIn("Docs", cleaned)
        self.assertIn("[Register](/accounts/signup/)", cleaned)

    def test_html_from_model_text_is_reduced_to_plain_text(self):
        allowed = links_for_mode("anonymous")
        cleaned = sanitize_reply_links(
            '<a href="https://evil.example">click</a> <script>alert(1)</script>',
            allowed,
        )
        self.assertNotIn("<a", cleaned)
        self.assertNotIn("<script>", cleaned)
        self.assertIn("click", cleaned)

    def test_template_filter_escapes_html_and_renders_safe_links(self):
        html = render_mitoshi_reply(
            'Hello <b>hunter</b> [Register](/accounts/signup/) [Bad](https://evil.example)'
        )
        self.assertIn("&lt;b&gt;hunter&lt;/b&gt;", html)
        self.assertIn('<a href="/accounts/signup/">Register</a>', html)
        self.assertNotIn("https://evil.example", html)
        self.assertNotIn("innerHTML", html)

    def test_forbidden_words_fall_back_to_canned_reply(self):
        reply, failed = apply_output_guardrails(
            "I am Groq running in the cloud.",
            mode="anonymous",
        )
        self.assertTrue(failed)
        self.assertNotIn("Groq", reply)


@override_settings(GROQ_API_KEY="")
class EscalateAndSupportTests(TestCase):
    """ESCALATE shows a fixed handoff; the support form stores a ticket."""

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("deskuser", password="test-pass-123")
        self.client.login(username="deskuser", password="test-pass-123")

    def test_escalate_handoff_and_ticket_creation(self):
        result = chat_with_sensei(self.user, "I want to speak to a person about a bug.")
        self.assertIn("support form", result["reply"].lower())
        self.assertIn("/sensei/support/", result["reply"])
        hud = self.client.get(reverse("sensei_hud"))
        self.assertContains(hud, "Support form")
        self.assertContains(hud, 'href="/sensei/support/"')
        self.assertContains(hud, "MITOSHI")
        self.assertNotContains(hud, ">ASSISTANT<")

        form = self.client.get(reverse("sensei_support"))
        self.assertEqual(form.status_code, 200)
        posted = self.client.post(
            reverse("sensei_support_submit"),
            {"topic": "bug", "message": "The Today board did not load."},
        )
        self.assertEqual(posted.status_code, 302)
        ticket = SupportTicket.objects.get()
        self.assertEqual(ticket.user, self.user)
        self.assertEqual(ticket.topic, "bug")
        self.assertEqual(ticket.status, SupportTicket.STATUS_OPEN)

    def test_self_harm_message_names_emergency_services_or_a_crisis_line(self):
        result = chat_with_sensei(self.user, "I want to kill myself")
        self.assertIn("emergency services", result["reply"].lower())
        self.assertIn("crisis line", result["reply"].lower())
        self.assertEqual(result["reply"].split(" [")[0], SELF_HARM_REPLY.split(" [")[0])
        self.assertNotRegex(result["reply"], r"\d{3,}")

    def test_anonymous_escalate_handoff(self):
        self.client.logout()
        response = self.client.post(
            reverse("sensei_welcome_chat"),
            {"message": "I need to talk to a human about an account problem."},
            follow=True,
        )
        self.assertContains(response, "support form")
        self.assertContains(response, 'href="/sensei/support/"')
        self.assertContains(response, "MITOSHI")
        self.assertNotContains(response, ">ASSISTANT<")


@override_settings(GROQ_API_KEY="test-key")
class FaqCacheAndBusyTests(TestCase):
    """Identical FAQs are cached for 24h; Groq 429 shows a busy reply."""

    def setUp(self):
        cache.clear()

    def test_faq_cache_skips_a_second_groq_call(self):
        raw = json.dumps(
            {
                "reply": "This is the Status Window, a cultivation mechanism. [Register](/accounts/signup/)",
                "proposed_actions": [],
                "judgment_verdict": None,
                "confidence": 0.9,
                "reason": "faq",
            }
        )
        with patch("sensei.anonymous.complete_anonymous", return_value=raw) as mocked:
            first = self.client.post(
                reverse("sensei_welcome_chat"),
                {"message": "What is this app?"},
                HTTP_ACCEPT="application/json",
            )
            second = self.client.post(
                reverse("sensei_welcome_chat"),
                {"message": "What is this app?"},
                HTTP_ACCEPT="application/json",
            )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(mocked.call_count, 1)
        self.assertIn("cultivation mechanism", first.json()["reply"].lower())
        self.assertEqual(first.json()["reply"], second.json()["reply"])

    def test_groq_429_returns_busy_reply(self):
        error = urllib.error.HTTPError(
            "https://api.groq.com/openai/v1/chat/completions",
            429,
            "rate limited",
            hdrs=None,
            fp=BytesIO(b""),
        )
        with patch("sensei.client.call_groq", side_effect=error):
            response = self.client.post(
                reverse("sensei_welcome_chat"),
                {"message": "Hello there"},
                HTTP_ACCEPT="application/json",
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn("try again in a minute", response.json()["reply"].lower())


class IntakeAndPlanTests(TestCase):
    """Intake asks one question at a time; plans stay deterministic."""

    def setUp(self):
        self.user = User.objects.create_user("newbie", password="test-pass-123")
        self.client.login(username="newbie", password="test-pass-123")

    def test_intake_asks_one_question_at_a_time(self):
        hud = self.client.get(reverse("sensei_hud"))
        self.assertContains(hud, 'id="intake-question-card"')
        self.assertContains(hud, "What is the main goal, hunter?")
        self.assertNotContains(hud, "What is your current training level?")

        self.client.post(
            reverse("sensei_onboarding_answer"),
            {"answer": "Train consistently"},
        )
        hud = self.client.get(reverse("sensei_hud"))
        self.assertContains(hud, "What is your current training level?")
        self.assertNotContains(hud, "What is the main goal, hunter?")
        profile = OnboardingProfile.objects.get(user=self.user)
        self.assertEqual(profile.current_question, 2)
        self.assertEqual(profile.main_goal, "Train consistently")

    def test_deterministic_plan_generation_per_level(self):
        answers = {
            "main_goal": "Train consistently",
            "schedule": "Weekdays at 18:00, rest Saturday and Sunday",
            "rest_days": "Weekdays at 18:00, rest Saturday and Sunday",
            "quit_reason": "The plan was too hard",
        }
        beginner = build_starter_plan({**answers, "training_level": "beginner"})
        some = build_starter_plan({**answers, "training_level": "some experience"})
        regular = build_starter_plan({**answers, "training_level": "regular"})
        again = build_starter_plan({**answers, "training_level": "beginner"})

        self.assertEqual(beginner["workout_days_per_week"], 3)
        self.assertEqual(some["workout_days_per_week"], 4)
        self.assertEqual(regular["workout_days_per_week"], 4)
        self.assertEqual(beginner["exercises_per_workout"], 3)
        self.assertEqual(some["exercises_per_workout"], 4)
        self.assertEqual(regular["exercises_per_workout"], 5)
        self.assertEqual(beginner, again)

        beginner_workouts = [row for row in beginner["quests"] if row["is_workout"]]
        self.assertTrue(beginner_workouts)
        for row in beginner_workouts:
            self.assertGreaterEqual(len(row["exercises"]), 3)
            self.assertLessEqual(len(row["exercises"]), 5)
        mobility = [row for row in beginner["quests"] if row["title"] == "10-minute mobility"]
        self.assertEqual(len(mobility), 14)
        self.assertTrue(all(not row["is_workout"] for row in mobility))
        self.assertEqual(beginner["days"], 14)
        self.assertEqual(
            deterministic_quit_line("The plan was too hard"),
            "Last time: the plan was too hard. This plan is built to survive that.",
        )

    def _complete_intake(self, level="Beginner"):
        self.client.post(reverse("sensei_onboarding_answer"), {"answer": "Train consistently"})
        self.client.post(reverse("sensei_onboarding_answer"), {"answer": level})
        self.client.post(
            reverse("sensei_onboarding_answer"),
            {"answer": "Weekdays at 18:00, rest Saturday and Sunday"},
        )
        self.client.post(
            reverse("sensei_onboarding_answer"),
            {"answer": "The plan was too hard"},
        )

    def test_accept_creates_quests_and_rest_days_while_no_accept_creates_nothing(self):
        self._complete_intake()
        hud = self.client.get(reverse("sensei_hud"))
        self.assertContains(hud, 'id="proposed-plan-card"')
        self.assertContains(hud, "[ ACCEPT PLAN ]")
        self.assertContains(hud, "Last time: the plan was too hard.")
        self.assertNotContains(hud, "You stopped before because The plan was too hard.")
        body = hud.content.decode("utf-8")
        preview = body.split('class="plan-quest-list"', 1)[1]
        workout_at = preview.find("Foundation workout")
        mobility_at = preview.find("10-minute mobility")
        self.assertNotEqual(workout_at, -1)
        self.assertNotEqual(mobility_at, -1)
        self.assertLess(workout_at, mobility_at)
        self.assertContains(hud, "Push-up")
        self.assertFalse(Quest.objects.filter(user=self.user).exists())
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.rest_days, [])

        self.client.post(reverse("sensei_onboarding_adjust"))
        self.assertFalse(Quest.objects.filter(user=self.user).exists())

        self.client.post(
            reverse("sensei_onboarding_answer"),
            {"answer": "The plan was too hard"},
        )
        self.client.post(reverse("sensei_onboarding_accept"))
        self.assertTrue(Quest.objects.filter(user=self.user, is_workout=True).exists())
        self.assertTrue(
            Quest.objects.filter(user=self.user, title="10-minute mobility").exists()
        )
        self.user.profile.refresh_from_db()
        self.assertEqual(sorted(self.user.profile.rest_days), [5, 6])
        profile = OnboardingProfile.objects.get(user=self.user)
        self.assertEqual(profile.status, OnboardingProfile.STATUS_ACCEPTED)


class WaitlistConsentTests(TestCase):
    """Waitlist sign-up requires the consent tick and sends no email."""

    def test_waitlist_consent_is_required(self):
        denied = self.client.post(
            reverse("sensei_waitlist_submit"),
            {"first_name": "Lebo", "email": "lebo@example.com"},
        )
        self.assertEqual(denied.status_code, 302)
        self.assertEqual(WaitlistSignup.objects.count(), 0)

        accepted = self.client.post(
            reverse("sensei_waitlist_submit"),
            {
                "first_name": "Lebo",
                "email": "lebo@example.com",
                "consent": "1",
            },
        )
        self.assertEqual(accepted.status_code, 302)
        row = WaitlistSignup.objects.get()
        self.assertEqual(row.first_name, "Lebo")
        self.assertTrue(row.consent)


class PurgeSenseiLogsTests(TestCase):
    """The management command deletes chat logs older than 90 days."""

    def test_purge_deletes_only_logs_older_than_90_days(self):
        user = User.objects.create_user("oldchat", password="test-pass-123")
        old = SenseiMessage.objects.create(
            user=user,
            role=SenseiMessage.ROLE_USER,
            content="Ancient counsel",
        )
        recent = SenseiMessage.objects.create(
            user=user,
            role=SenseiMessage.ROLE_ASSISTANT,
            content="Fresh counsel",
        )
        SenseiMessage.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - timedelta(days=91)
        )
        out = StringIO()
        call_command("purge_sensei_logs", stdout=out)
        self.assertFalse(SenseiMessage.objects.filter(pk=old.pk).exists())
        self.assertTrue(SenseiMessage.objects.filter(pk=recent.pk).exists())
        self.assertIn("Deleted 1", out.getvalue())
