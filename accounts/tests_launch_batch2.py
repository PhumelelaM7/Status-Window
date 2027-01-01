"""Launch batch 2: email, password reset, unique emails, legal, export, CSRF."""

import json
from io import BytesIO
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

from django.contrib.auth.models import User
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.emails import duplicate_email_groups, email_is_taken
from accounts.legal import LEGAL_CONSENT_VERSION
from core.email_backends import BREVO_SEND_URL, BrevoEmailBackend
from goals.models import Goal, GoalCompletionReport
from quests.models import Quest, QuestExercise, Exercise
from sensei.models import SenseiMessage


SIGNUP_DATA = {
    "username": "newhunter",
    "email": "NewHunter@Example.com",
    "password1": "Complex-pass-123",
    "password2": "Complex-pass-123",
    "consent": "on",
}


class BrevoEmailBackendTests(TestCase):
    """Brevo HTTP backend posts JSON and never talks to the network in tests."""

    def _message(self):
        message = mail.EmailMultiAlternatives(
            subject="Reset",
            body="Plain body",
            from_email="noreply@example.com",
            to=["hunter@example.com"],
        )
        message.attach_alternative("<p>HTML body</p>", "text/html")
        return message

    def test_posts_plain_text_and_html_with_api_key_header(self):
        captured = {}

        def fake_urlopen(request, timeout=None):
            captured["url"] = request.full_url
            captured["timeout"] = timeout
            captured["headers"] = {k.lower(): v for k, v in request.header_items()}
            captured["body"] = json.loads(request.data.decode("utf-8"))
            response = MagicMock()
            response.status = 201
            response.getcode.return_value = 201
            response.__enter__.return_value = response
            response.__exit__.return_value = False
            return response

        backend = BrevoEmailBackend(
            fail_silently=False,
            timeout=15,
            api_key="test-brevo-key",
        )
        with override_settings(DEFAULT_FROM_EMAIL="noreply@example.com"):
            with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                sent = backend.send_messages([self._message()])

        self.assertEqual(sent, 1)
        self.assertEqual(captured["url"], BREVO_SEND_URL)
        self.assertEqual(captured["timeout"], 15)
        self.assertEqual(captured["headers"]["api-key"], "test-brevo-key")
        self.assertEqual(captured["body"]["sender"]["name"], "Status Window")
        self.assertEqual(captured["body"]["sender"]["email"], "noreply@example.com")
        self.assertEqual(captured["body"]["textContent"], "Plain body")
        self.assertEqual(captured["body"]["htmlContent"], "<p>HTML body</p>")
        self.assertEqual(captured["body"]["to"], [{"email": "hunter@example.com"}])

    def test_failure_logs_without_secrets_and_stays_silent(self):
        backend = BrevoEmailBackend(
            fail_silently=True,
            api_key="super-secret-brevo-key",
        )
        error = HTTPError(
            BREVO_SEND_URL,
            401,
            "unauthorized",
            hdrs=None,
            fp=BytesIO(b'{"message":"bad key"}'),
        )
        with override_settings(DEFAULT_FROM_EMAIL="noreply@example.com"):
            with patch("urllib.request.urlopen", side_effect=error):
                with self.assertLogs("core.email_backends", level="ERROR") as logs:
                    sent = backend.send_messages([self._message()])
        self.assertEqual(sent, 0)
        joined = "\n".join(logs.output)
        self.assertIn("HTTP 401", joined)
        self.assertNotIn("super-secret-brevo-key", joined)

    def test_fail_silently_false_raises_without_leaking_key(self):
        backend = BrevoEmailBackend(
            fail_silently=False,
            api_key="super-secret-brevo-key",
        )
        with override_settings(DEFAULT_FROM_EMAIL="noreply@example.com"):
            with patch(
                "urllib.request.urlopen",
                side_effect=URLError("offline"),
            ):
                with self.assertRaises(RuntimeError) as raised:
                    backend.send_messages([self._message()])
        self.assertNotIn("super-secret-brevo-key", str(raised.exception))

    def test_settings_pick_console_when_key_missing(self):
        from django.conf import settings

        # The test runner swaps MAILERS to locmem. The live key is still
        # cleared so a developer .env cannot send real mail from tests.
        self.assertEqual(settings.BREVO_API_KEY, "")
        self.assertIn(
            settings.MAILERS["default"]["BACKEND"],
            {
                "django.core.mail.backends.console.EmailBackend",
                "django.core.mail.backends.locmem.EmailBackend",
            },
        )


class PasswordResetTests(TestCase):
    """Branded reset pages, Mitoshi mail, and no account enumeration."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="reset hunter".replace(" ", ""),
            email="hunter@example.com",
            password="test-pass-123",
        )

    def test_login_page_has_forgot_password_link(self):
        response = self.client.get(reverse("login"))
        self.assertContains(response, "Forgot password?")
        self.assertContains(response, reverse("password_reset"))
        self.assertContains(response, "USERNAME OR EMAIL")

    def test_reset_form_uses_app_theme(self):
        response = self.client.get(reverse("password_reset"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "[ RESET PASSWORD ]")
        self.assertContains(response, "csrfmiddlewaretoken")
        self.assertContains(response, "hud-frame")
        self.assertNotContains(response, "Django administration")

    def test_reset_done_links_back_to_login_and_hides_account_existence(self):
        known = self.client.post(
            reverse("password_reset"),
            {"email": "hunter@example.com"},
        )
        self.assertRedirects(known, reverse("password_reset_done"))
        unknown = self.client.post(
            reverse("password_reset"),
            {"email": "nobody@example.com"},
        )
        self.assertRedirects(unknown, reverse("password_reset_done"))
        done = self.client.get(reverse("password_reset_done"))
        self.assertContains(done, "If that email is on an account")
        self.assertContains(done, reverse("login"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Mitoshi", mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].subject, "Status Window password reset")
        self.assertTrue(mail.outbox[0].alternatives)

    def test_reset_complete_page_is_branded(self):
        response = self.client.get(reverse("password_reset_complete"))
        self.assertContains(response, "[ PASSWORD SET ]")
        self.assertContains(response, reverse("login"))


class UniqueEmailAndLoginTests(TestCase):
    """Case-insensitive unique emails and login by username or email."""

    def test_signup_rejects_email_that_differs_only_by_case(self):
        User.objects.create_user(
            username="first",
            email="NewHunter@Example.com",
            password="test-pass-123",
        )
        response = self.client.post(reverse("signup"), SIGNUP_DATA)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already used")
        self.assertFalse(User.objects.filter(username="newhunter").exists())

    def test_signup_requires_consent_and_stores_timestamp(self):
        missing = dict(SIGNUP_DATA)
        missing.pop("consent")
        blocked = self.client.post(reverse("signup"), missing)
        self.assertEqual(blocked.status_code, 200)
        self.assertFalse(User.objects.filter(username="newhunter").exists())

        created = self.client.post(reverse("signup"), SIGNUP_DATA)
        self.assertEqual(created.status_code, 302)
        user = User.objects.get(username="newhunter")
        self.assertEqual(user.email.lower(), "newhunter@example.com")
        self.assertIsNotNone(user.profile.terms_consent_at)
        self.assertEqual(user.profile.terms_consent_version, LEGAL_CONSENT_VERSION)

    def test_profile_email_edit_rejects_taken_address(self):
        owner = User.objects.create_user(
            username="owner",
            email="owner@example.com",
            password="test-pass-123",
        )
        User.objects.create_user(
            username="other",
            email="taken@example.com",
            password="test-pass-123",
        )
        self.client.login(username="owner", password="test-pass-123")
        response = self.client.post(
            reverse("profile"),
            {"save_email": "1", "email": "Taken@Example.com"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already used")
        owner.refresh_from_db()
        self.assertEqual(owner.email, "owner@example.com")

    def test_login_accepts_username_or_email(self):
        User.objects.create_user(
            username="emaillogin",
            email="LoginHunter@Example.com",
            password="test-pass-123",
        )
        by_name = self.client.post(
            reverse("login"),
            {"username": "emaillogin", "password": "test-pass-123"},
        )
        self.assertEqual(by_name.status_code, 302)
        self.client.logout()
        by_email = self.client.post(
            reverse("login"),
            {"username": "loginhunter@example.com", "password": "test-pass-123"},
        )
        self.assertEqual(by_email.status_code, 302)

    def test_email_taken_check_ignores_case(self):
        User.objects.create_user("a", email="Same@Example.com", password="x")
        self.assertTrue(email_is_taken("SAME@example.com"))
        self.assertEqual(duplicate_email_groups(), {})


class LegalPageTests(TestCase):
    """Privacy, terms, footer, and draft note."""

    def test_privacy_and_terms_are_public_drafts(self):
        privacy = self.client.get(reverse("privacy"))
        terms = self.client.get(reverse("terms"))
        for response in (privacy, terms):
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "Draft, last updated 1 January 2027")
            self.assertContains(response, "MostOdd Software Solutions, South Africa")
            self.assertContains(response, reverse("sensei_support"))
        self.assertContains(privacy, "Groq Inc.")
        self.assertContains(privacy, "United States")
        self.assertContains(privacy, "90 days")
        self.assertContains(privacy, "special personal information")
        self.assertContains(privacy, "purge_sensei_logs")

    def test_footer_links_on_login_and_signup(self):
        for name in ("login", "signup"):
            response = self.client.get(reverse(name))
            self.assertContains(response, reverse("privacy"))
            self.assertContains(response, reverse("terms"))

    def test_signup_page_shows_consent_checkbox(self):
        response = self.client.get(reverse("signup"))
        self.assertContains(
            response,
            "I agree to the Terms and Privacy Policy and consent to processing of my health-related workout data",
        )
        self.assertContains(response, "csrfmiddlewaretoken")
        self.assertIn("no-store", response["Cache-Control"])


class AccountExportAndDeleteTests(TestCase):
    """Download JSON and delete the account plus private proofs."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="exportme",
            email="exportme@example.com",
            password="test-pass-123",
        )
        self.other = User.objects.create_user(
            username="keepme",
            email="keepme@example.com",
            password="test-pass-123",
        )
        self.client.login(username="exportme", password="test-pass-123")
        self.quest = Quest.objects.create(
            user=self.user,
            title="Morning lift",
            scheduled_date="2027-01-01",
            is_workout=True,
        )
        exercise = Exercise.objects.first()
        if exercise is not None:
            QuestExercise.objects.create(
                quest=self.quest,
                exercise=exercise,
                pain_flagged=True,
            )
        self.goal = Goal.objects.create(
            user=self.user,
            title="Stay consistent",
            why_it_matters="Health",
            success_definition="Four weeks",
        )
        SenseiMessage.objects.create(
            user=self.user,
            role=SenseiMessage.ROLE_USER,
            content="I trained today.",
        )
        Quest.objects.create(
            user=self.other,
            title="Other quest",
            scheduled_date="2027-01-01",
        )

    def test_export_contains_own_data_only(self):
        response = self.client.get(reverse("export_account"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment", response["Content-Disposition"])
        payload = json.loads(response.content)
        self.assertEqual(payload["account"]["username"], "exportme")
        self.assertEqual(payload["profile"]["rank"], "E")
        titles = [quest["title"] for quest in payload["quests"]]
        self.assertIn("Morning lift", titles)
        self.assertNotIn("Other quest", titles)
        self.assertEqual(payload["goals"][0]["title"], "Stay consistent")
        self.assertEqual(payload["sensei_messages"][0]["content"], "I trained today.")
        self.assertTrue(payload["workouts"])

    def test_delete_requires_password_and_typed_confirm(self):
        page = self.client.get(reverse("delete_account"))
        self.assertContains(page, "DELETE MY ACCOUNT")
        bad = self.client.post(
            reverse("delete_account"),
            {"password": "wrong", "confirm": "DELETE"},
        )
        self.assertEqual(bad.status_code, 200)
        self.assertTrue(User.objects.filter(username="exportme").exists())
        mistype = self.client.post(
            reverse("delete_account"),
            {"password": "test-pass-123", "confirm": "delete"},
        )
        self.assertEqual(mistype.status_code, 200)
        self.assertTrue(User.objects.filter(username="exportme").exists())

    def test_delete_removes_user_rows_and_proof_file(self):
        report = GoalCompletionReport.objects.create(
            user=self.user,
            goal=self.goal,
            text="I finished the block and logged every session with notes.",
            verdict=GoalCompletionReport.VERDICT_PASS,
            proof_image=SimpleUploadedFile(
                "proof.jpg",
                b"\xff\xd8\xff" + b"0" * 32,
                content_type="image/jpeg",
            ),
        )
        stored_name = report.proof_image.name
        storage = report.proof_image.storage
        self.assertTrue(storage.exists(stored_name))

        response = self.client.post(
            reverse("delete_account"),
            {"password": "test-pass-123", "confirm": "DELETE"},
        )
        self.assertRedirects(response, reverse("account_deleted"))
        self.assertFalse(User.objects.filter(username="exportme").exists())
        self.assertFalse(Quest.objects.filter(title="Morning lift").exists())
        self.assertFalse(Goal.objects.filter(title="Stay consistent").exists())
        self.assertFalse(SenseiMessage.objects.filter(content="I trained today.").exists())
        self.assertTrue(User.objects.filter(username="keepme").exists())
        self.assertFalse(storage.exists(stored_name))
        goodbye = self.client.get(reverse("account_deleted"))
        self.assertContains(goodbye, "[ ACCOUNT CLOSED ]")
        status = self.client.get(reverse("profile"))
        self.assertEqual(status.status_code, 302)


class CsrfSignupTests(TestCase):
    """Signup CSRF token, no-store headers, and themed failure page."""

    def test_signup_get_sets_csrf_cookie_and_token(self):
        client = Client(enforce_csrf_checks=True)
        response = client.get(reverse("signup"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "csrfmiddlewaretoken")
        self.assertIn("csrftoken", response.cookies)
        self.assertIn("no-store", response["Cache-Control"])

    def test_signup_post_without_token_shows_themed_refresh_page(self):
        client = Client(enforce_csrf_checks=True)
        client.get(reverse("signup"))
        response = client.post(reverse("signup"), SIGNUP_DATA)
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "Refresh the page and try again", status_code=403)
        self.assertContains(response, "[ SYSTEM ]", status_code=403)
        self.assertNotContains(response, "Django", status_code=403)

    def test_signup_post_with_token_succeeds(self):
        client = Client(enforce_csrf_checks=True)
        page = client.get(reverse("signup"))
        html = page.content.decode()
        marker = 'name="csrfmiddlewaretoken" value="'
        start = html.index(marker) + len(marker)
        token = html[start:html.index('"', start)]
        data = dict(SIGNUP_DATA)
        data["csrfmiddlewaretoken"] = token
        response = client.post(reverse("signup"), data)
        self.assertEqual(response.status_code, 302)
