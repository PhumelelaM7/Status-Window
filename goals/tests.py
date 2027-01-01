"""Tests for earned goal completion: Report to Mitoshi."""

import json
import tempfile
from datetime import datetime, time, timedelta
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from goals.completion import compute_pattern_flags, fallback_goal_verdict, linked_quest_stats
from goals.models import Goal, GoalCompletionReport
from goals.proof import prepare_proof_image, validate_proof_image, ProofImageError
from quests.models import Quest
from sensei.models import RestrictionState, ThothAudience
from sensei.services import get_active_restriction, judge_goal_completion
from sensei.unlocks import grant_full_unlock


PASS_REPORT = (
    "I ran 5 kilometres without stopping on the river path, "
    "finished in 32 minutes, and logged the split times in my notes. "
    "The success definition was to finish without walking."
)
SHORT_BUT_VALID = "I finished the planned work and wrote the result down."
def _real_image_bytes(fmt):
    """Build a tiny real image so Pillow can re-save proof uploads."""

    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (16, 16), (180, 40, 40)).save(buffer, format=fmt)
    return buffer.getvalue()


JPEG_BYTES = _real_image_bytes("JPEG")
PNG_BYTES = _real_image_bytes("PNG")
WEBP_BYTES = _real_image_bytes("WEBP")


def make_goal(user, title="Run 5km without stopping", major=False):
    return Goal.objects.create(
        user=user,
        title=title,
        why_it_matters="Build the habit",
        success_definition="Finish without walking",
        is_major=major,
    )


def age_goal(goal, hours=25):
    Goal.objects.filter(id=goal.id).update(
        created_at=timezone.now() - timedelta(hours=hours)
    )
    goal.refresh_from_db()
    return goal


def jpeg_upload(name="proof.jpg"):
    return SimpleUploadedFile(name, JPEG_BYTES, content_type="image/jpeg")


@override_settings(GROQ_API_KEY="")
class GoalCompletionReportTests(TestCase):
    """Report form, pre-checks, verdicts, cooldown, honesty, and proof."""

    def setUp(self):
        self.media = tempfile.TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        self.private_media = tempfile.TemporaryDirectory()
        self.addCleanup(self.private_media.cleanup)
        self.media_override = override_settings(
            MEDIA_ROOT=self.media.name,
            PRIVATE_MEDIA_ROOT=self.private_media.name,
        )
        self.media_override.enable()
        self.addCleanup(self.media_override.disable)

        self.user = User.objects.create_user("goalhunter", password="test-pass-123")
        self.other = User.objects.create_user("othergoal", password="test-pass-123")
        grant_full_unlock(self.user)
        grant_full_unlock(self.other)
        self.client.login(username="goalhunter", password="test-pass-123")
        self.goal = age_goal(make_goal(self.user))

    def report_url(self, goal=None):
        return reverse("report_goal_complete", args=[(goal or self.goal).id])

    def submit(self, goal=None, **extra):
        data = {"text": extra.pop("text", PASS_REPORT)}
        data.update(extra)
        return self.client.post(self.report_url(goal), data)

    def test_complete_opens_report_form_instead_of_completing(self):
        page = self.client.get(self.report_url())
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "[ REPORT TO MITOSHI ]")
        self.assertContains(page, "What did you achieve? Be specific.")
        self.assertContains(page, "Honesty is never punished harder than a lie caught.")
        self.goal.refresh_from_db()
        self.assertFalse(self.goal.is_completed)
        detail = self.client.get(reverse("goal_detail", args=[self.goal.id]))
        self.assertContains(detail, "Complete")
        self.assertNotContains(detail, "Mark Goal Complete")

    def test_precheck_blocks_when_linked_quests_under_seventy_percent(self):
        Quest.objects.create(
            user=self.user,
            title="Done",
            goal=self.goal,
            scheduled_date=timezone.localdate(),
            is_completed=True,
        )
        Quest.objects.create(
            user=self.user,
            title="Open one",
            goal=self.goal,
            scheduled_date=timezone.localdate(),
            is_completed=False,
        )
        Quest.objects.create(
            user=self.user,
            title="Open two",
            goal=self.goal,
            scheduled_date=timezone.localdate(),
            is_completed=False,
        )
        response = self.submit()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "2 linked quests remain")
        self.goal.refresh_from_db()
        self.assertFalse(self.goal.is_completed)
        self.assertEqual(GoalCompletionReport.objects.filter(goal=self.goal).count(), 0)

    def test_precheck_blocks_goal_younger_than_24_hours(self):
        young = make_goal(self.user, title="Brand new goal")
        response = self.submit(goal=young)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "less than 24 hours old")
        young.refresh_from_db()
        self.assertFalse(young.is_completed)
        self.assertEqual(GoalCompletionReport.objects.filter(goal=young).count(), 0)

    def test_major_goal_requires_proof(self):
        major = age_goal(make_goal(self.user, title="Major race", major=True))
        response = self.submit(goal=major)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Major goals require proof")
        major.refresh_from_db()
        self.assertFalse(major.is_completed)
        self.assertEqual(GoalCompletionReport.objects.filter(goal=major).count(), 0)

        with_url = self.submit(goal=major, proof_url="https://example.com/finish")
        self.assertEqual(ThothAudience.objects.filter(goal=major).count(), 1)
        self.assertRedirects(
            with_url,
            reverse(
                "thoth_audience",
                args=[ThothAudience.objects.get(goal=major).id],
            ),
        )

    def test_image_validation_rejects_non_image_content(self):
        fake = SimpleUploadedFile(
            "proof.jpg",
            b"this is not an image",
            content_type="image/jpeg",
        )
        response = self.client.post(
            self.report_url(),
            {"text": PASS_REPORT, "proof_image": fake},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "JPEG, PNG, or WebP")
        self.assertEqual(GoalCompletionReport.objects.count(), 0)

        too_big = SimpleUploadedFile(
            "big.jpg",
            JPEG_BYTES + b"\x00" * (3 * 1024 * 1024),
            content_type="image/jpeg",
        )
        big = self.client.post(
            self.report_url(),
            {"text": PASS_REPORT, "proof_image": too_big},
        )
        self.assertContains(big, "3 MB")

        ok = self.client.post(
            self.report_url(),
            {"text": PASS_REPORT, "proof_image": jpeg_upload("shot.jpg")},
        )
        report = GoalCompletionReport.objects.get(goal=self.goal)
        self.assertTrue(report.proof_image.name.startswith(f"goal_proofs/{self.user.id}/"))
        self.assertEqual(ok.status_code, 302)

    def test_sniff_accepts_jpeg_png_webp_and_rejects_text(self):
        self.assertEqual(validate_proof_image(BytesIO(JPEG_BYTES)), "jpeg")
        self.assertEqual(validate_proof_image(BytesIO(PNG_BYTES)), "png")
        self.assertEqual(validate_proof_image(BytesIO(WEBP_BYTES)), "webp")
        with self.assertRaises(ProofImageError):
            validate_proof_image(BytesIO(b"not-an-image-file"))

    def test_pass_marks_complete_and_opens_thoth_audience(self):
        start_points = self.user.profile.points
        start_xp = self.user.profile.xp
        response = self.submit()
        self.goal.refresh_from_db()
        self.assertTrue(self.goal.is_completed)
        self.assertFalse(self.goal.is_active)
        audience = ThothAudience.objects.get(goal=self.goal)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "PASS")
        self.assertContains(
            response,
            "Passed. Next time, bring proof for your archive and +15 XP.",
        )
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.points, start_points + 50)
        self.assertGreaterEqual(self.user.profile.xp, start_xp + 50)
        report = GoalCompletionReport.objects.get(goal=self.goal)
        self.assertEqual(report.verdict, "pass")
        self.assertEqual(report.proof_bonus_xp, 0)
        history = self.client.get(reverse("goal_detail", args=[self.goal.id]))
        # Pending audience middleware may redirect; accept the decree first.
        if history.status_code == 302:
            self.client.post(reverse("thoth_accept", args=[audience.id]))
            history = self.client.get(reverse("goal_detail", args=[self.goal.id]))
        self.assertContains(history, "[ REPORT HISTORY ]")
        self.assertContains(history, "PASS")
        self.assertContains(history, PASS_REPORT[:40])

    def test_partial_awards_xp_and_enforces_one_hour_cooldown(self):
        start_xp = self.user.profile.xp
        start_points = self.user.profile.points
        response = self.submit(text=SHORT_BUT_VALID)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "PARTIAL")
        self.assertContains(response, "Missing:")
        self.goal.refresh_from_db()
        self.assertFalse(self.goal.is_completed)
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.points, start_points)
        self.assertEqual(self.user.profile.xp, start_xp + 10)
        blocked = self.submit(text=PASS_REPORT)
        self.assertContains(blocked, "report again")
        self.assertEqual(
            GoalCompletionReport.objects.filter(goal=self.goal).count(),
            1,
        )
        report = GoalCompletionReport.objects.get(goal=self.goal)
        GoalCompletionReport.objects.filter(id=report.id).update(
            created_at=timezone.now() - timedelta(hours=1, minutes=1)
        )
        later = self.submit(text=PASS_REPORT)
        self.goal.refresh_from_db()
        self.assertTrue(self.goal.is_completed)
        self.assertEqual(later.status_code, 200)
        self.assertContains(later, "PASS")

    def test_fail_then_second_fail_opens_penalty_zone(self):
        fail_payload = json.dumps({
            "reply": "This report does not match the oath.",
            "proposed_actions": [],
            "judgment_verdict": "fail",
            "confidence": 0.9,
            "reason": "The report does not show the goal was done.",
            "missing": "",
        })
        with override_settings(GROQ_API_KEY="test-key"):
            with patch("sensei.client.call_groq", return_value=fail_payload):
                first = self.submit()
                self.assertContains(first, "FAIL")
                self.assertIsNone(get_active_restriction(self.user))
                self.goal.refresh_from_db()
                self.assertFalse(self.goal.is_completed)
                second = self.submit()
                self.assertContains(second, "FAIL")
        restriction = get_active_restriction(self.user)
        self.assertIsNotNone(restriction)
        self.assertTrue(restriction.recovery_quest_title)
        self.assertEqual(
            GoalCompletionReport.objects.filter(goal=self.goal, verdict="fail").count(),
            2,
        )
        self.assertTrue(
            RestrictionState.objects.filter(user=self.user, is_active=True).exists()
        )

    def test_honesty_checkbox_caps_fail_at_partial(self):
        fail_payload = json.dumps({
            "reply": "This report does not match the oath.",
            "proposed_actions": [],
            "judgment_verdict": "fail",
            "confidence": 0.9,
            "reason": "The report does not show the goal was done.",
            "missing": "",
        })
        start_xp = self.user.profile.xp
        with override_settings(GROQ_API_KEY="test-key"):
            with patch("sensei.client.call_groq", return_value=fail_payload):
                response = self.submit(honesty="on")
        self.assertContains(response, "PARTIAL")
        self.assertNotContains(response, "FAIL")
        report = GoalCompletionReport.objects.get(goal=self.goal)
        self.assertEqual(report.verdict, "partial")
        self.assertTrue(report.honesty_admitted)
        self.assertIsNone(get_active_restriction(self.user))
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.xp, start_xp + 10)
        self.goal.refresh_from_db()
        self.assertFalse(self.goal.is_completed)

    def test_pattern_flags_late_night_before_start_and_burst(self):
        today = timezone.localdate()
        late = timezone.make_aware(datetime.combine(today, time(23, 45)))
        early_start = time(9, 0)
        before = timezone.make_aware(datetime.combine(today, time(8, 0)))
        burst_base = timezone.make_aware(datetime.combine(today, time(10, 0)))

        Quest.objects.create(
            user=self.user,
            title="Late tick",
            goal=self.goal,
            scheduled_date=today,
            start_time=time(7, 0),
            is_completed=True,
            completed_at=late,
        )
        Quest.objects.create(
            user=self.user,
            title="Before start",
            goal=self.goal,
            scheduled_date=today,
            start_time=early_start,
            is_completed=True,
            completed_at=before,
        )
        for index in range(5):
            Quest.objects.create(
                user=self.user,
                title=f"Burst {index}",
                goal=self.goal,
                scheduled_date=today,
                start_time=time(9, 30),
                is_completed=True,
                completed_at=burst_base + timedelta(seconds=20 * index),
            )

        flags = compute_pattern_flags(self.goal)
        self.assertGreater(flags["late_night_share"], 0)
        self.assertEqual(flags["late_night_count"], 1)
        self.assertGreaterEqual(flags["completed_before_start_count"], 1)
        self.assertTrue(flags["burst_of_five_in_two_minutes"])
        self.assertIn("completed_before_start", flags["major_flags"])
        self.assertIn("completion_burst", flags["major_flags"])
        self.assertTrue(flags["has_major_flags"])

    def test_groq_fallback_passes_long_report_and_partials_short_one(self):
        stats = linked_quest_stats(self.goal)
        flags = compute_pattern_flags(self.goal)
        verdict, _reason, _missing = fallback_goal_verdict(
            PASS_REPORT, stats, flags, proof_required=False, proof_present=False
        )
        self.assertEqual(verdict, "pass")
        short, _r, missing = fallback_goal_verdict(
            SHORT_BUT_VALID, stats, flags, proof_required=False, proof_present=False
        )
        self.assertEqual(short, "partial")
        self.assertTrue(missing)

        result = judge_goal_completion(self.user, self.goal, SHORT_BUT_VALID)
        self.assertEqual(result["verdict"], "partial")
        self.assertTrue(result["used_fallback"])
        self.goal.refresh_from_db()
        self.assertFalse(self.goal.is_completed)

        long_goal = age_goal(make_goal(self.user, title="Write the dawn notes"))
        passed = judge_goal_completion(self.user, long_goal, PASS_REPORT)
        self.assertEqual(passed["verdict"], "pass")
        self.assertTrue(passed["used_fallback"])
        long_goal.refresh_from_db()
        self.assertTrue(long_goal.is_completed)

    def test_uncomplete_still_reverses_points_and_xp(self):
        self.submit()
        audience = ThothAudience.objects.get(goal=self.goal)
        self.client.post(reverse("thoth_accept", args=[audience.id]))
        self.user.profile.refresh_from_db()
        points_after = self.user.profile.points
        xp_after = self.user.profile.xp
        undo = self.client.post(reverse("toggle_goal_complete", args=[self.goal.id]))
        self.assertRedirects(undo, reverse("goal_detail", args=[self.goal.id]))
        self.goal.refresh_from_db()
        self.assertFalse(self.goal.is_completed)
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.points, points_after - 50)
        self.assertEqual(self.user.profile.xp, xp_after - 50)

    def test_cannot_report_another_users_goal(self):
        foreign = age_goal(make_goal(self.other, title="Secret goal"))
        response = self.client.get(self.report_url(foreign))
        self.assertEqual(response.status_code, 404)

    def test_proof_bonus_awarded_on_pass_only(self):
        start_xp = self.user.profile.xp
        passed = self.submit(proof_url="https://example.com/finish-line")
        self.assertEqual(passed.status_code, 302)
        report = GoalCompletionReport.objects.get(goal=self.goal)
        self.assertEqual(report.verdict, "pass")
        self.assertEqual(report.proof_bonus_xp, 15)
        self.user.profile.refresh_from_db()
        self.assertGreaterEqual(self.user.profile.xp, start_xp + 50 + 15)
        audience = ThothAudience.objects.get(goal=self.goal)
        page = self.client.get(reverse("thoth_audience", args=[audience.id]))
        self.assertContains(page, "Proof bonus: +15 XP")

        partial_goal = age_goal(make_goal(self.user, title="Partial with proof"))
        before_partial = self.user.profile.xp
        partial = self.submit(
            goal=partial_goal,
            text=SHORT_BUT_VALID,
            proof_url="https://example.com/partial",
        )
        self.assertContains(partial, "PARTIAL")
        self.assertNotContains(partial, "Proof bonus")
        partial_report = GoalCompletionReport.objects.get(goal=partial_goal)
        self.assertEqual(partial_report.proof_bonus_xp, 0)
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.xp, before_partial + 10)

        fail_goal = age_goal(make_goal(self.user, title="Fail with proof"))
        fail_payload = json.dumps({
            "reply": "This report does not match the oath.",
            "proposed_actions": [],
            "judgment_verdict": "fail",
            "confidence": 0.9,
            "reason": "The report does not show the goal was done.",
            "missing": "",
        })
        before_fail = self.user.profile.xp
        with override_settings(GROQ_API_KEY="test-key"):
            with patch("sensei.client.call_groq", return_value=fail_payload):
                failed = self.submit(
                    goal=fail_goal,
                    proof_url="https://example.com/fail",
                )
        self.assertContains(failed, "FAIL")
        self.assertNotContains(failed, "Proof bonus")
        fail_report = GoalCompletionReport.objects.get(goal=fail_goal)
        self.assertEqual(fail_report.proof_bonus_xp, 0)
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.xp, before_fail)

    def test_proof_bonus_reversed_when_goal_is_uncompleted(self):
        self.submit(proof_url="https://docs.example.com/commit")
        audience = ThothAudience.objects.get(goal=self.goal)
        self.client.post(reverse("thoth_accept", args=[audience.id]))
        self.user.profile.refresh_from_db()
        xp_after = self.user.profile.xp
        undo = self.client.post(reverse("toggle_goal_complete", args=[self.goal.id]))
        self.assertRedirects(undo, reverse("goal_detail", args=[self.goal.id]))
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.xp, xp_after - 50 - 15)

    def test_proof_archive_lists_owner_reports_only(self):
        empty = self.client.get(reverse("proof_archive"))
        self.assertEqual(empty.status_code, 200)
        self.assertContains(empty, "[ PROOF ARCHIVE ]")
        self.assertContains(empty, "Your Proof Archive is empty")

        self.submit(proof_url="https://github.com/example/status-window/commit/abc")
        audience = ThothAudience.objects.get(goal=self.goal)
        self.client.post(reverse("thoth_accept", args=[audience.id]))
        mine = self.client.get(reverse("proof_archive"))
        self.assertContains(mine, self.goal.title)
        self.assertContains(mine, "PASS")
        self.assertContains(mine, "github.com")
        self.assertContains(mine, PASS_REPORT[:40])

        GoalCompletionReport.objects.create(
            user=self.other,
            goal=age_goal(make_goal(self.other, title="Secret proof goal")),
            text=PASS_REPORT,
            proof_url="https://secret.example/proof",
            verdict=GoalCompletionReport.VERDICT_PASS,
        )
        hidden = self.client.get(reverse("proof_archive"))
        self.assertNotContains(hidden, "Secret proof goal")
        self.assertNotContains(hidden, "secret.example")

        self.client.logout()
        self.client.login(username="othergoal", password="test-pass-123")
        theirs = self.client.get(reverse("proof_archive"))
        self.assertContains(theirs, "Secret proof goal")
        self.assertNotContains(theirs, self.goal.title)

        goals_page = self.client.get(reverse("goal_list"))
        self.assertContains(goals_page, "Proof Archive")
        status = self.client.get(reverse("profile"))
        self.assertContains(status, "Proof Archive")

    def test_nudge_shown_only_on_pass_without_proof(self):
        no_proof = self.submit()
        self.assertContains(
            no_proof,
            "Passed. Next time, bring proof for your archive and +15 XP.",
        )

        with_proof_goal = age_goal(make_goal(self.user, title="Pass with proof"))
        with_proof = self.submit(
            goal=with_proof_goal,
            proof_url="https://example.com/done",
        )
        self.assertEqual(with_proof.status_code, 302)
        audience = ThothAudience.objects.get(goal=with_proof_goal)
        self.client.post(reverse("thoth_accept", args=[audience.id]))
        thoth = self.client.get(reverse("thoth_audience", args=[audience.id]))
        self.assertNotContains(
            thoth,
            "Passed. Next time, bring proof for your archive and +15 XP.",
        )

        partial_goal = age_goal(make_goal(self.user, title="Partial no proof"))
        partial = self.submit(goal=partial_goal, text=SHORT_BUT_VALID)
        self.assertContains(partial, "PARTIAL")
        self.assertNotContains(
            partial,
            "Passed. Next time, bring proof for your archive and +15 XP.",
        )


@override_settings(GROQ_API_KEY="")
class PrivateProofAccessTests(TestCase):
    """Proof images stream only to the owner and never sit on public /media/."""

    def setUp(self):
        self.media = tempfile.TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        self.private_media = tempfile.TemporaryDirectory()
        self.addCleanup(self.private_media.cleanup)
        self.override = override_settings(
            MEDIA_ROOT=self.media.name,
            PRIVATE_MEDIA_ROOT=self.private_media.name,
        )
        self.override.enable()
        self.addCleanup(self.override.disable)

        self.user = User.objects.create_user("proofowner", password="test-pass-123")
        self.other = User.objects.create_user("proofother", password="test-pass-123")
        grant_full_unlock(self.user)
        grant_full_unlock(self.other)
        self.client.login(username="proofowner", password="test-pass-123")
        self.goal = age_goal(make_goal(self.user))

    def _submit_with_image(self):
        response = self.client.post(
            reverse("report_goal_complete", args=[self.goal.id]),
            {"text": PASS_REPORT, "proof_image": jpeg_upload("shot.jpg")},
        )
        self.assertEqual(response.status_code, 302)
        return GoalCompletionReport.objects.get(goal=self.goal)

    def test_owner_can_open_proof_image(self):
        report = self._submit_with_image()
        audience = ThothAudience.objects.get(goal=self.goal)
        self.client.post(reverse("thoth_accept", args=[audience.id]))
        url = reverse("goal_proof_image", args=[report.id])
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page["Content-Type"], "image/jpeg")
        archive = self.client.get(reverse("proof_archive"))
        self.assertContains(archive, url)
        self.assertNotContains(archive, "/media/goal_proofs/")

    def test_other_user_gets_404(self):
        report = self._submit_with_image()
        self.client.logout()
        self.client.login(username="proofother", password="test-pass-123")
        response = self.client.get(reverse("goal_proof_image", args=[report.id]))
        self.assertEqual(response.status_code, 404)

    def test_anonymous_is_redirected(self):
        report = self._submit_with_image()
        self.client.logout()
        response = self.client.get(reverse("goal_proof_image", args=[report.id]))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/sensei/welcome/", response["Location"])

    def test_public_media_does_not_serve_proofs(self):
        report = self._submit_with_image()
        public_guess = f"/media/{report.proof_image.name}"
        response = self.client.get(public_guess)
        self.assertEqual(response.status_code, 404)
        stored = Path(self.private_media.name) / report.proof_image.name
        self.assertTrue(stored.exists())
        leaked = Path(self.media.name) / report.proof_image.name
        self.assertFalse(leaked.exists())

    def test_exif_is_stripped_on_upload(self):
        from PIL import Image

        image = Image.new("RGB", (20, 20), (10, 80, 160))
        exif = image.getexif()
        exif[0x010F] = "SecretCam"
        buffer = BytesIO()
        image.save(buffer, format="JPEG", exif=exif)
        upload = SimpleUploadedFile(
            "exif.jpg",
            buffer.getvalue(),
            content_type="image/jpeg",
        )
        cleaned = prepare_proof_image(upload)
        cleaned.seek(0)
        saved = Image.open(cleaned)
        self.assertFalse(saved.getexif().get(0x010F))

        response = self.client.post(
            reverse("report_goal_complete", args=[self.goal.id]),
            {
                "text": PASS_REPORT,
                "proof_image": SimpleUploadedFile(
                    "exif.jpg",
                    buffer.getvalue(),
                    content_type="image/jpeg",
                ),
            },
        )
        self.assertEqual(response.status_code, 302)
        report = GoalCompletionReport.objects.get(goal=self.goal)
        stored = Image.open(report.proof_image.path)
        self.assertFalse(stored.getexif().get(0x010F))

    def test_move_goal_proofs_is_idempotent(self):
        report = self._submit_with_image()
        name = report.proof_image.name
        private_path = Path(self.private_media.name) / name
        public_path = Path(self.media.name) / name
        public_path.parent.mkdir(parents=True, exist_ok=True)
        public_path.write_bytes(private_path.read_bytes())
        private_path.unlink()

        out = StringIO()
        call_command("move_goal_proofs", stdout=out)
        self.assertTrue(private_path.exists())
        self.assertFalse(public_path.exists())
        self.assertIn("Moved 1", out.getvalue())

        again = StringIO()
        call_command("move_goal_proofs", stdout=again)
        self.assertIn("skipped 1", again.getvalue())
        self.assertTrue(private_path.exists())

