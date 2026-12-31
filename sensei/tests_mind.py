"""Tests for Mitoshi Mind Training drills, scoring, and unlocks."""

from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from goals.models import Goal
from quests.models import Quest
from sensei.drills import DRILL_ORDER, all_drills, get_drill
from sensei.mind import (
    MIND_TRAINING_POINTS,
    MIND_TRAINING_XP,
    complete_mind_training,
    parse_recall_score,
    todays_drill_key,
    todays_session,
)
from sensei.models import MindTrainingCompletion, RestrictionState
from sensei.persona import PERSONA_VERSION, build_system_prompt, persona_text_for_owner
from sensei.services import SenseiValidationError
from sensei.unlocks import (
    FEATURE_MIND_TRAINING,
    STEP_FOCUS,
    evaluate_unlocks,
    feature_unlocked,
    grant_full_unlock,
)


FORBIDDEN_BRANDS = (
    "jim kwik",
    "kwik",
    "faster",
    "limitless",
)


class DrillLibraryTests(TestCase):
    """The drill library is deterministic and complete."""

    def test_library_has_at_least_eight_phone_drills(self):
        drills = all_drills()
        self.assertGreaterEqual(len(drills), 8)
        self.assertEqual(len(DRILL_ORDER), len(drills))
        required_keys = {
            "memory_palace",
            "chunking",
            "active_recall",
            "names_faces",
            "number_pegs",
            "word_list",
            "focus_breath",
            "brain_health",
        }
        self.assertTrue(required_keys.issubset({drill["key"] for drill in drills}))
        for drill in drills:
            self.assertTrue(drill["title"])
            self.assertGreaterEqual(drill["duration_minutes"], 3)
            self.assertLessEqual(drill["duration_minutes"], 5)
            self.assertTrue(drill["self_check"])
            self.assertGreaterEqual(drill["score_max"], 1)
            self.assertIsNotNone(get_drill(drill["key"]))

    def test_daily_rotation_is_stable_per_user_and_date(self):
        hunter = User.objects.create_user("rotate", password="test-pass-123")
        other = User.objects.create_user("rotate2", password="test-pass-123")
        today = timezone.localdate()
        first = todays_drill_key(hunter, today)
        self.assertEqual(first, todays_drill_key(hunter, today))
        tomorrow = today + timedelta(days=1)
        # Across a full cycle the hunter sees every drill.
        seen = {
            todays_drill_key(hunter, today + timedelta(days=offset))
            for offset in range(len(DRILL_ORDER))
        }
        self.assertEqual(seen, set(DRILL_ORDER))
        session = todays_session(hunter, today)
        self.assertEqual(session["key"], first)
        self.assertTrue(session["steps"])
        # Same inputs rebuild the same prompts.
        self.assertEqual(session, todays_session(hunter, today))
        self.assertIn(todays_drill_key(other, today), DRILL_ORDER)
        self.assertIn(todays_drill_key(hunter, tomorrow), DRILL_ORDER)


class MindTrainingFlowTests(TestCase):
    """Completion awards once, validates score, and respects locks."""

    def setUp(self):
        self.user = User.objects.create_user("mindhunter", password="test-pass-123")
        self.client.login(username="mindhunter", password="test-pass-123")
        Goal.objects.create(
            user=self.user,
            title="Train the mind",
            why_it_matters="Focus",
            success_definition="Daily drills",
        )
        self.assertEqual(evaluate_unlocks(self.user).step, STEP_FOCUS)
        self.assertTrue(feature_unlocked(self.user, FEATURE_MIND_TRAINING))

    def test_hud_shows_todays_drill_when_unlocked(self):
        hud = self.client.get(reverse("sensei_hud"))
        self.assertContains(hud, "[ MIND TRAINING ]")
        session = todays_session(self.user)
        self.assertContains(hud, session["title"])
        self.assertContains(hud, "SELF-CHECK")
        self.assertContains(hud, "[ MARK DRILL DONE ]")

    def test_complete_awards_once_per_day(self):
        session = todays_session(self.user)
        score = f"4/{session['score_max']}" if session["score_max"] >= 4 else "1"
        first = self.client.post(
            reverse("sensei_mind_complete"),
            {"score": score, "drill_key": session["key"]},
        )
        self.assertRedirects(first, reverse("sensei_hud"))
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.points, MIND_TRAINING_POINTS)
        self.assertEqual(self.user.profile.xp, MIND_TRAINING_XP)
        self.assertEqual(MindTrainingCompletion.objects.filter(user=self.user).count(), 1)

        second = self.client.post(
            reverse("sensei_mind_complete"),
            {"score": score, "drill_key": session["key"]},
            follow=True,
        )
        self.assertContains(second, "already complete today")
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.points, MIND_TRAINING_POINTS)
        self.assertEqual(self.user.profile.xp, MIND_TRAINING_XP)
        self.assertEqual(MindTrainingCompletion.objects.filter(user=self.user).count(), 1)

        hud = self.client.get(reverse("sensei_hud"))
        self.assertContains(hud, "COMPLETE")
        self.assertContains(hud, f"SCORE {MindTrainingCompletion.objects.get(user=self.user).score}/")

    def test_score_validation_rejects_bad_values(self):
        session = todays_session(self.user)
        with self.assertRaises(SenseiValidationError):
            parse_recall_score("", session["score_max"])
        with self.assertRaises(SenseiValidationError):
            parse_recall_score("nope", session["score_max"])
        with self.assertRaises(SenseiValidationError):
            parse_recall_score("-1", session["score_max"])
        with self.assertRaises(SenseiValidationError):
            parse_recall_score(str(session["score_max"] + 1), session["score_max"])
        with self.assertRaises(SenseiValidationError):
            parse_recall_score(f"1/{session['score_max'] + 1}", session["score_max"])
        self.assertEqual(parse_recall_score("0", session["score_max"]), 0)
        self.assertEqual(
            parse_recall_score(f"{session['score_max']}/{session['score_max']}", session["score_max"]),
            session["score_max"],
        )

        response = self.client.post(
            reverse("sensei_mind_complete"),
            {"score": "99/99", "drill_key": session["key"]},
            follow=True,
        )
        self.assertContains(response, "Score must")
        self.assertFalse(MindTrainingCompletion.objects.filter(user=self.user).exists())
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.points, 0)

    def test_penalty_zone_freezes_xp_but_keeps_points(self):
        RestrictionState.objects.create(
            user=self.user,
            is_active=True,
            penalty_tier=1,
            locked_features=["rank_progress"],
            reason="Freeze mind XP",
            expires_at=timezone.now() + timedelta(hours=24),
            recovery_quest_title="Recovery Quest: 20-minute focused reset",
        )
        session = todays_session(self.user)
        complete_mind_training(self.user, "1", drill_key=session["key"])
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.points, MIND_TRAINING_POINTS)
        self.assertEqual(self.user.profile.xp, 0)
        completion = MindTrainingCompletion.objects.get(user=self.user)
        self.assertEqual(completion.xp_awarded, 0)
        self.assertEqual(completion.points_awarded, MIND_TRAINING_POINTS)

    def test_optional_quest_lands_on_today(self):
        session = todays_session(self.user)
        response = self.client.post(reverse("sensei_mind_quest"))
        self.assertRedirects(response, reverse("sensei_hud"))
        quest = Quest.objects.get(user=self.user, title=f"Mind training: {session['title']}")
        self.assertEqual(quest.category, Quest.OPTIONAL)
        self.assertEqual(quest.scheduled_date, timezone.localdate())
        again = self.client.post(reverse("sensei_mind_quest"), follow=True)
        self.assertContains(again, "already on Today")
        self.assertEqual(
            Quest.objects.filter(
                user=self.user,
                title=f"Mind training: {session['title']}",
            ).count(),
            1,
        )


class MindTrainingLockTests(TestCase):
    """Mind Training stays closed until the first goal, then opens."""

    def setUp(self):
        self.user = User.objects.create_user("lockedmind", password="test-pass-123")
        self.client.login(username="lockedmind", password="test-pass-123")

    def test_locked_before_first_goal(self):
        self.assertFalse(feature_unlocked(self.user, FEATURE_MIND_TRAINING))
        hud = self.client.get(reverse("sensei_hud"))
        self.assertContains(hud, "[ MIND TRAINING ]")
        self.assertContains(hud, "[ LOCKED ] Create your first goal to open Mind Training.")
        self.assertNotContains(hud, "[ MARK DRILL DONE ]")

        blocked = self.client.post(
            reverse("sensei_mind_complete"),
            {"score": "3"},
            follow=True,
        )
        self.assertContains(blocked, "[ LOCKED ] Create your first goal to open Mind Training.")
        self.assertFalse(MindTrainingCompletion.objects.filter(user=self.user).exists())
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.points, 0)

        quest_blocked = self.client.post(reverse("sensei_mind_quest"), follow=True)
        self.assertContains(
            quest_blocked,
            "[ LOCKED ] Create your first goal to open Mind Training.",
        )
        self.assertFalse(Quest.objects.filter(user=self.user).exists())

    def test_grandfathered_user_gets_mind_training(self):
        veteran = User.objects.create_user("veteranmind", password="test-pass-123")
        grant_full_unlock(veteran, grandfathered=True)
        self.assertTrue(feature_unlocked(veteran, FEATURE_MIND_TRAINING))
        self.client.login(username="veteranmind", password="test-pass-123")
        hud = self.client.get(reverse("sensei_hud"))
        self.assertContains(hud, "[ MARK DRILL DONE ]")
        self.assertNotContains(hud, "[ LOCKED ] Create your first goal to open Mind Training.")


class MindTrainingPersonaTests(TestCase):
    """Persona v2 coaches drills and never uses forbidden brand names."""

    def test_persona_version_and_mode_section(self):
        self.assertEqual(PERSONA_VERSION, "mitoshi-v3")
        prompt = build_system_prompt("signed_in", unlock_step=3)
        self.assertIn("mitoshi-v3", prompt)
        self.assertIn("memory palace", prompt.lower())
        self.assertIn("see a doctor", prompt.lower())
        self.assertIn("cultivation mechanism", prompt.lower())
        self.assertIn("consistency in all things", prompt.lower())
        self.assertIn("Give me a memory drill.", json_blob())
        owner = persona_text_for_owner()
        self.assertIn("MIND TRAINING MODE", owner)
        self.assertIn("I only recalled 2 of 5 items.", owner)

    def test_persona_and_drills_contain_no_forbidden_brand_names(self):
        blobs = [
            build_system_prompt("anonymous"),
            build_system_prompt("signed_in"),
            persona_text_for_owner(),
            " ".join(
                f"{drill['title']} {drill['mitoshi_line']} {drill['self_check']}"
                for drill in all_drills()
            ),
        ]
        haystack = "\n".join(blobs).lower()
        for brand in FORBIDDEN_BRANDS:
            self.assertNotIn(brand, haystack)


def json_blob():
    """Few-shot text used by the persona version test."""

    from sensei.persona import build_chat_messages
    import json

    return json.dumps(build_chat_messages("signed_in"))
