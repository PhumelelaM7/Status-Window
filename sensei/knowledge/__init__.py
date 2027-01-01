"""Locked, versioned Status Window facts and in-app link allowlist.

The JSON files in this package are the only facts Mitoshi may treat
as verified. Loaders refuse a missing lock flag so a casual edit
cannot silently become live knowledge.
"""

import json
from pathlib import Path


KNOWLEDGE_DIR = Path(__file__).resolve().parent
FACTS_PATH = KNOWLEDGE_DIR / "app_facts.json"
LINKS_PATH = KNOWLEDGE_DIR / "allowed_links.json"


def _load_locked_json(path):
    """Read a locked JSON file and require version + locked=true."""

    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} must be a JSON object.")
    if not data.get("locked"):
        raise ValueError(f"{path.name} is not locked.")
    if not str(data.get("version") or "").strip():
        raise ValueError(f"{path.name} needs a version.")
    return data


def load_app_facts():
    """Return the locked app-facts document."""

    return _load_locked_json(FACTS_PATH)


def load_allowed_links():
    """Return the locked allowlist document."""

    data = _load_locked_json(LINKS_PATH)
    links = data.get("links") or []
    if not isinstance(links, list):
        raise ValueError("allowed_links.json links must be a list.")
    return data


CORE_FACT_KEYS = (
    "what_it_is",
    "outside_facts",
    "creator",
)

# Extra question words that should pull a locked section even when
# the section key itself is not in the hunter's wording.
SECTION_KEYWORDS = {
    "ranks": ("rank", "level", "status"),
    "xp_and_points": ("xp", "point", "points", "reward"),
    "quests_and_tiers": ("quest", "quests", "today", "tier", "essential", "pick"),
    "workouts_are_the_backbone": ("workout", "train", "training", "exercise"),
    "workout_quests_and_rest_days": (
        "workout",
        "rest",
        "exercise",
        "pain",
        "mobility",
    ),
    "streaks": ("streak",),
    "penalty_zone": ("penalty", "recovery"),
    "judgments": ("judge", "judgment", "verdict"),
    "goal_reports_and_proof": ("goal", "report", "proof", "archive"),
    "thoth_and_decrees": ("thoth", "title", "decree", "hall"),
    "mind_training": ("mind", "memory", "focus", "brain", "drill"),
    "unlock_ladder": ("unlock", "ladder"),
    "morning_briefing": ("briefing", "morning", "remember"),
    "toughness_ethic": (
        "toughness",
        "one more",
        "reckoning",
        "hard thing",
        "pain",
        "excuse",
        "honesty",
    ),
    "install_as_app": ("install", "pwa", "iphone", "android"),
    "visitor_front_desk": ("register", "waitlist", "visitor", "signup", "sign up"),
}


def facts_for_mode(mode):
    """Fact set for visitors (front desk) or members (coaching)."""

    facts = load_app_facts()
    shared_keys = (
        "version",
        "app_name",
        "what_it_is",
        "cultivation_line",
        "workouts_are_the_backbone",
        "ranks",
        "xp_and_points",
        "quests_and_tiers",
        "workout_quests_and_rest_days",
        "streaks",
        "penalty_zone",
        "judgments",
        "goal_reports_and_proof",
        "thoth_and_decrees",
        "mind_training",
        "unlock_ladder",
        "morning_briefing",
        "toughness_ethic",
        "install_as_app",
        "outside_facts",
        "creator",
    )
    payload = {key: facts[key] for key in shared_keys if key in facts}
    if mode == "anonymous":
        payload["visitor_front_desk"] = facts.get("visitor_front_desk") or {}
        payload["allowed_actions"] = [
            "Answer FAQs from the locked facts.",
            "Offer Register as the primary next step.",
            "Offer the updates sign-up form.",
            "Point to the support form when a handoff is needed.",
        ]
    else:
        payload["allowed_actions"] = [
            "Coach training, quests, goals, focus, and Mind Training.",
            "Propose a quest or goal for the hunter to confirm.",
            "Judge only when a judgment request is supplied.",
            "Point to the support form when a handoff is needed.",
        ]
    return payload


def links_for_mode(mode):
    """Allowlisted routes the current login state may share."""

    links = []
    for item in load_allowed_links().get("links") or []:
        if not isinstance(item, dict):
            continue
        login_required = bool(item.get("login_required"))
        if mode == "anonymous" and login_required:
            continue
        links.append(
            {
                "name": str(item.get("name") or "").strip(),
                "label": str(item.get("label") or "").strip(),
                "url": str(item.get("url") or "").strip(),
                "login_required": login_required,
            }
        )
    return links


def _question_matches_section(key, question):
    """True when the question names a facts section or a related keyword."""

    blob = str(question or "").strip().lower()
    if not blob:
        return False
    label = str(key or "").replace("_", " ").strip().lower()
    if label and label in blob:
        return True
    for part in label.split():
        if len(part) > 3 and part in blob:
            return True
    return any(token in blob for token in SECTION_KEYWORDS.get(key, ()))


def _select_section_value(key, value, question):
    """Keep a matched section, or only the nested keys the question names."""

    if not isinstance(value, dict):
        return value
    blob = str(question or "").strip().lower()
    section_named = bool(str(key or "").replace("_", " ").strip().lower() in blob)
    matched = {
        sub_k: sub_v
        for sub_k, sub_v in value.items()
        if sub_v and _question_matches_section(sub_k, question)
    }
    if matched:
        return matched
    if section_named:
        return value
    blob_words = [
        word
        for word in blob.replace("?", " ").replace(",", " ").split()
        if len(word) > 3
    ]
    narrowed = {}
    for sub_k, sub_v in value.items():
        if not sub_v:
            continue
        haystack = f"{sub_k.replace('_', ' ')} {sub_v}".lower()
        if any(word in haystack for word in blob_words):
            narrowed[sub_k] = sub_v
    return narrowed


def select_facts_for_question(mode, question=""):
    """Always-on core facts plus sections that match the hunter's question."""

    facts = facts_for_mode(mode)
    selected = {key: facts[key] for key in CORE_FACT_KEYS if key in facts}
    for key, value in facts.items():
        if key in selected or key == "allowed_actions":
            continue
        if _question_matches_section(key, question):
            chosen = _select_section_value(key, value, question)
            if chosen:
                selected[key] = chosen
    return selected
