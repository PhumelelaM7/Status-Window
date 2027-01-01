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
