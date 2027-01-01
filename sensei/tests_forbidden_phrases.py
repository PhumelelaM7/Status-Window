"""Banned catchphrases must not appear in templates, prompts, or facts."""

from pathlib import Path

from django.test import SimpleTestCase

from sensei.knowledge import load_app_facts
from sensei.persona import build_system_prompt, persona_text_for_owner
from sensei.reckoning import build_reckoning_messages


ROOT = Path(__file__).resolve().parent.parent

# Needles live only in this test. Product copy must stay original.
BANNED_PHRASES = (
    "stay hard",
    "cookie jar",
    "40% rule",
    "40 percent rule",
    "accountability mirror",
    "callous",
    "who's gonna carry the boats",
    "who is gonna carry the boats",
    "taking souls",
    "goggins",
    "can't hurt me",
    "never finished",
)


def _iter_product_files():
    """Templates, persona/prompt modules, and locked facts."""

    patterns = (
        "templates/**/*.html",
        "**/templates/**/*.html",
        "sensei/persona.py",
        "sensei/briefing.py",
        "sensei/reckoning.py",
        "sensei/guardrails.py",
        "sensei/knowledge/*.json",
        "quests/toughness.py",
        "quests/templates/**/*.html",
    )
    seen = set()
    for pattern in patterns:
        for path in ROOT.glob(pattern):
            if path.is_file() and path not in seen:
                seen.add(path)
                yield path


class ForbiddenPhraseTests(SimpleTestCase):
    """The toughness ethic stays in Mitoshi's own words."""

    def test_banned_catchphrases_are_absent_from_templates_prompts_and_facts(self):
        blobs = []
        for path in _iter_product_files():
            blobs.append((str(path.relative_to(ROOT)), path.read_text(encoding="utf-8")))
        blobs.append(("persona_prompt_signed_in", build_system_prompt("signed_in")))
        blobs.append(("persona_prompt_anonymous", build_system_prompt("anonymous")))
        blobs.append(("persona_owner_dump", persona_text_for_owner()))
        blobs.append(("app_facts", str(load_app_facts())))
        blobs.append(
            (
                "reckoning_prompt",
                str(
                    build_reckoning_messages(
                        "I delayed the session.",
                        "I avoided the work.",
                        "I will start earlier.",
                    )
                ),
            )
        )
        hits = []
        for label, text in blobs:
            lowered = text.lower()
            for phrase in BANNED_PHRASES:
                if phrase in lowered:
                    hits.append(f"{label}: {phrase}")
        self.assertEqual(hits, [])
