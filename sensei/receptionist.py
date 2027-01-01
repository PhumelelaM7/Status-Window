"""Front-desk receptionist helpers for Mitoshi.

One Mitoshi voice. Visitors get front-desk facts and links.
Members get coaching facts and links. Patterns follow the Toni
receptionist reference; that module is not imported.
"""

import hashlib
import re

from django.core.cache import cache

from .guardrails import (
    BUSY_REPLY,
    apply_output_guardrails,
    handoff_reply,
    is_escalate_reply,
    link_guidance,
    looks_like_escalation,
    looks_like_self_harm,
)
from .knowledge import links_for_mode, load_app_facts, select_facts_for_question


FAQ_CACHE_SECONDS = 24 * 60 * 60
MAX_HISTORY_TURNS = 4
CHAT_TEMPERATURE = 0.6

EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
PASSWORD_RE = re.compile(
    r"\b(?:password|passwd|pwd)\b\s*[:=]?\s*\S+",
    re.IGNORECASE,
)
FAQ_PREFIXES = (
    "what ",
    "what's ",
    "whats ",
    "how ",
    "who ",
    "when ",
    "where ",
    "why ",
    "can i ",
    "do i ",
    "does ",
    "is ",
    "are ",
)


def format_locked_knowledge(locked_knowledge):
    """Serialize structured facts for the system prompt, Toni-style."""

    if isinstance(locked_knowledge, str):
        return locked_knowledge.strip()
    if not isinstance(locked_knowledge, dict):
        return ""
    lines = []
    for key, value in locked_knowledge.items():
        if value is None or value == "":
            continue
        if isinstance(value, list):
            items = []
            for item in value:
                if isinstance(item, dict):
                    parts = [f"{k}: {v}" for k, v in item.items() if v]
                    if parts:
                        items.append("; ".join(parts))
                elif item:
                    items.append(str(item).strip())
            if items:
                lines.append(f"- {key}: " + " | ".join(items))
        elif isinstance(value, dict):
            parts = [f"{sub_k}: {sub_v}" for sub_k, sub_v in value.items() if sub_v]
            if parts:
                lines.append(f"- {key}: " + " | ".join(parts))
        else:
            lines.append(f"- {key}: {str(value).strip()}")
    return "\n".join(lines)


def conversation_guidance(mode):
    """Labelled conversation rules, including ESCALATE and Tony."""

    facts = load_app_facts()
    creator = facts.get("creator") or "Tony"
    lines = [
        "Conversation guidance:",
        "- Answer the question asked. Share only facts that fit. 1 to 3 short sentences.",
        f"- If a question is outside the locked facts, say {creator} (the creator) can confirm. Do not invent an answer.",
        "- Never ask for passwords, emails, API keys, or proof images.",
        "- Pain, numbness, or tingling means stop. Rest days stay free.",
        "- Reply exactly ESCALATE for bugs, account problems, injury, medical or self-harm topics, repeat frustration, or a request to speak to a person. Do not escalate ordinary FAQs, greetings, or training questions.",
    ]
    if mode == "anonymous":
        lines.append(
            "Visitor: registration is the next step. proposed_actions must be []. judgment_verdict must be null."
        )
    else:
        lines.append(
            "Member: coach the next unlock step. You may propose a quest or goal; the hunter must confirm it."
        )
    return "\n".join(lines)


def build_labelled_system_prompt(mode, persona_block, user_context="", question=""):
    """Build the system prompt from labelled parts, Toni-style.

    User context stays in a separate block so hunter stats never
    mix into the locked facts. Only the core facts and sections
    that match `question` are injected.
    """

    facts = select_facts_for_question(mode, question)
    links = links_for_mode(mode)
    parts = [
        "PERSONA AND TONE",
        persona_block.strip(),
        "",
        "LOCKED FACTS",
        format_locked_knowledge(facts),
        "",
        "ALLOWED LINKS",
        link_guidance(links),
        "",
        "CONVERSATION GUIDANCE",
        conversation_guidance(mode),
    ]
    prompt = "\n".join(parts)
    context = (user_context or "").strip()
    if context:
        prompt += "\n\nUSER CONTEXT\n" + context
    return prompt


def trim_history_turns(history, max_turns=MAX_HISTORY_TURNS):
    """Keep the last `max_turns` user/assistant turns."""

    cleaned = []
    for row in history or []:
        role = row.get("role")
        content = str(row.get("content") or "").strip()
        if role in {"user", "assistant"} and content:
            cleaned.append({"role": role, "content": content})
    limit = max(0, int(max_turns)) * 2
    if limit == 0:
        return []
    return cleaned[-limit:]


def redact_for_model(text):
    """Strip emails and password-like snippets before a Groq call."""

    value = str(text or "")
    value = EMAIL_RE.sub("[redacted-email]", value)
    value = PASSWORD_RE.sub("password [redacted]", value)
    return value


def redact_messages(messages):
    """Copy a message list with PII redacted from every content field."""

    cleaned = []
    for row in messages or []:
        item = dict(row)
        if "content" in item:
            item["content"] = redact_for_model(item.get("content"))
        cleaned.append(item)
    return cleaned


def normalize_faq_question(text):
    """Collapse whitespace and case so identical FAQs share a cache key."""

    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def is_faq_question(text):
    """True when the message looks like a factual FAQ."""

    lowered = normalize_faq_question(text)
    if not lowered:
        return False
    if lowered.endswith("?"):
        return True
    return lowered.startswith(FAQ_PREFIXES)


def faq_cache_key(mode, question, user_id=None):
    """Stable cache key for one mode + question pair.

    Signed-in model replies, if cached at all, include the user id.
    Global keys are reserved for deterministic FAQ answers and for
    anonymous replies, which carry no personal stats.
    """

    material = f"{mode}:{normalize_faq_question(question)}"
    if user_id is not None:
        material = f"{material}:user:{int(user_id)}"
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
    return f"mitoshi-faq:{digest}"


def cache_safe_payload(payload):
    """Copy a payload and drop proposed_actions before caching."""

    cleaned = dict(payload or {})
    cleaned["proposed_actions"] = []
    return cleaned


def get_cached_faq(mode, question, user_id=None):
    """Return a cached FAQ payload, or None."""

    if not is_faq_question(question):
        return None
    cached = cache.get(faq_cache_key(mode, question, user_id=user_id))
    if not cached:
        return None
    return cache_safe_payload(cached)


def set_cached_faq(mode, question, payload, user_id=None):
    """Store a FAQ payload for 24 hours. Never stores proposed_actions."""

    if not is_faq_question(question):
        return
    cache.set(
        faq_cache_key(mode, question, user_id=user_id),
        cache_safe_payload(payload),
        FAQ_CACHE_SECONDS,
    )


def deterministic_faq_reply(question, mode="anonymous"):
    """Answer a common FAQ from locked facts, with a safe allowlisted link.

    Used when Groq is missing and as a stable visitor front-desk
    answer. Returns None when the question is not a known FAQ.
    """

    facts = load_app_facts()
    lowered = normalize_faq_question(question)
    if not lowered:
        return None

    def with_link(text, label, url):
        return f"{text} [{label}]({url})"

    if any(token in lowered for token in ("what is this", "what is the app", "what is status", "what's this")):
        text = (
            f"{facts['what_it_is']} Working out is the backbone. "
            "Begin when you are ready, hunter."
        )
        if mode == "anonymous":
            return with_link(text, "Register", "/accounts/signup/")
        return with_link(text, "Mitoshi Sensei", "/sensei/")

    if "rank" in lowered:
        text = facts["ranks"]["ladder"] + " " + facts["ranks"]["floors"]
        if mode == "anonymous":
            return with_link(text + " Register to begin.", "Register", "/accounts/signup/")
        return with_link(text, "Status", "/accounts/profile/")

    if "install" in lowered or "home screen" in lowered or "as an app" in lowered:
        install = facts["install_as_app"]
        text = f"{install['pwa']} {install['android']} {install['iphone']}"
        if mode == "anonymous":
            return with_link(text, "Register", "/accounts/signup/")
        return text

    if "proof" in lowered or "archive" in lowered:
        proof = facts["goal_reports_and_proof"]
        text = f"{proof['proof_bonus']} {proof['proof_archive']}"
        if mode == "anonymous":
            return with_link(text + " Register to keep a Proof Archive.", "Register", "/accounts/signup/")
        return with_link(text, "Proof Archive", "/goals/proof/")

    if "unlock" in lowered or "ladder" in lowered:
        text = facts["unlock_ladder"]["steps"]
        if mode == "anonymous":
            return with_link(text + " Register to begin.", "Register", "/accounts/signup/")
        return with_link(text, "Mitoshi Sensei", "/sensei/")

    if "workout" in lowered or "rest day" in lowered or "exercise" in lowered:
        workout = facts["workout_quests_and_rest_days"]
        text = f"{facts['workouts_are_the_backbone']} {workout['rest_days']}"
        if mode == "anonymous":
            return with_link(text + " Register to train.", "Register", "/accounts/signup/")
        return with_link(text, "Today", "/")

    if "penalty" in lowered:
        text = facts["penalty_zone"]["what"] + " " + facts["penalty_zone"]["exit"]
        if mode == "anonymous":
            return with_link(text + " Register to enter the System.", "Register", "/accounts/signup/")
        return with_link(text, "Mitoshi Sensei", "/sensei/")

    if "thoth" in lowered:
        text = facts["thoth_and_decrees"]["master"] + " " + facts["thoth_and_decrees"]["hall"]
        if mode == "anonymous":
            return with_link(text + " Register to begin.", "Register", "/accounts/signup/")
        return with_link(text, "Mitoshi Sensei", "/sensei/")

    if "mind training" in lowered or "memory" in lowered:
        text = facts["mind_training"]["unlock"] + " " + facts["mind_training"]["drills"]
        if mode == "anonymous":
            return with_link(text + " Register to begin.", "Register", "/accounts/signup/")
        return with_link(text, "Mitoshi Sensei", "/sensei/")

    if "briefing" in lowered:
        return facts["morning_briefing"]["what"]

    if "waitlist" in lowered or "updates" in lowered:
        if mode == "anonymous":
            return with_link(
                facts["visitor_front_desk"]["waitlist"],
                "Updates sign-up",
                "/sensei/waitlist/",
            )
        return facts["visitor_front_desk"]["waitlist"]

    if is_faq_question(question) and mode == "anonymous":
        return with_link(
            f"{facts['what_it_is']} {facts['outside_facts']} Begin when you are ready, hunter.",
            "Register",
            "/accounts/signup/",
        )
    return None


def faq_payload(reply, reason="faq"):
    """JSON-shaped FAQ payload matching the Sensei parser."""

    return {
        "reply": reply,
        "proposed_actions": [],
        "judgment_verdict": None,
        "confidence": 0.9,
        "reason": reason,
        "missing": "",
    }


def prepare_chat_reply(raw_reply, user_text, mode):
    """Turn a model reply into a guarded hunter-facing reply.

    Returns a dict with reply, escalate, self_harm, busy, fallback.
    """

    if looks_like_self_harm(user_text):
        return {
            "reply": handoff_reply(user_text),
            "escalate": True,
            "self_harm": True,
            "busy": False,
            "fallback": False,
        }
    if looks_like_escalation(user_text) or is_escalate_reply(raw_reply):
        return {
            "reply": handoff_reply(user_text),
            "escalate": True,
            "self_harm": looks_like_self_harm(user_text),
            "busy": False,
            "fallback": False,
        }
    safe, failed = apply_output_guardrails(raw_reply, mode=mode)
    return {
        "reply": safe,
        "escalate": False,
        "self_harm": False,
        "busy": False,
        "fallback": failed,
    }


def busy_payload():
    """Friendly 429 / Groq-error payload."""

    return faq_payload(BUSY_REPLY, reason="busy")
