"""Groq Free chat client for Mitoshi Sensei.

Stdlib-only: urllib.request + json. No extra pip packages.
When the API key is missing, the daily cap is hit, Groq rate-limits,
or the request errors, callers get a deterministic in-character
fallback so the HUD and tests keep working offline.
"""

import json
import logging
import os
import urllib.error
import urllib.request
from datetime import datetime, time

from django.conf import settings
from django.utils import timezone

from .models import SenseiMessage


logger = logging.getLogger(__name__)

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "llama-3.3-70b-versatile"
DEFAULT_DAILY_TURN_LIMIT = 15
REQUEST_TIMEOUT_SECONDS = 20
# Groq's Cloudflare edge rejects Python's default urllib User-Agent with 403/1010.
GROQ_USER_AGENT = "StatusWindow/1.0 (+https://statuswindow.pythonanywhere.com)"
ANON_TOKEN_FLOOR = 500
SIGNED_IN_TOKEN_FLOOR = 700
BRIEFING_MAX_TOKENS = 300
THOTH_MAX_TOKENS = 400
JSON_RETRY_TOKEN_CAP = 1200


def _http_error_body(exc):
    """Read a Groq HTTP error body once and cache it on the exception."""

    cached = getattr(exc, "_groq_error_body", None)
    if cached is not None:
        return cached
    body = ""
    try:
        raw = exc.read() if hasattr(exc, "read") else b""
        if isinstance(raw, bytes):
            body = raw.decode("utf-8", errors="replace")
        else:
            body = str(raw or "")
    except Exception:
        body = ""
    try:
        exc._groq_error_body = body
    except Exception:
        pass
    return body


def groq_error_code(exc):
    """Return the Groq JSON error `code` field, or empty string."""

    cached = getattr(exc, "groq_error_code", None)
    if cached is not None:
        return cached
    code = ""
    body = _http_error_body(exc) if isinstance(exc, urllib.error.HTTPError) else ""
    if body:
        try:
            data = json.loads(body)
        except (TypeError, ValueError, json.JSONDecodeError):
            data = None
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict) and err.get("code"):
                code = str(err.get("code"))
            elif data.get("code"):
                code = str(data.get("code"))
    try:
        exc.groq_error_code = code
    except Exception:
        pass
    return code


def _log_groq_failure(exc):
    """Log a Groq failure without the API key or request body."""

    http_code = getattr(exc, "code", None)
    error_code = groq_error_code(exc) if isinstance(exc, urllib.error.HTTPError) else ""
    if error_code:
        logger.warning(
            "Groq call failed: %s (HTTP %s) code=%s",
            type(exc).__name__,
            http_code if http_code is not None else "n/a",
            error_code,
        )
        return
    logger.warning(
        "Groq call failed: %s (HTTP %s)",
        type(exc).__name__,
        http_code if http_code is not None else "n/a",
    )


def _chat_fallback_json(user_text, mode):
    """FAQ facts when they match; otherwise the busy line."""

    from .receptionist import deterministic_faq_reply, faq_payload

    reply = deterministic_faq_reply(user_text, mode=mode)
    if reply:
        return json.dumps(faq_payload(reply, reason="faq-facts"))
    return json.dumps(fallback_payload(kind="busy", user_text=user_text))


def groq_api_key():
    """Return the Groq API key from Django settings or the environment.

    An explicitly empty GROQ_API_KEY setting stays empty. Tests set
    that value so a leftover process env cannot send live traffic.
    """

    if hasattr(settings, "GROQ_API_KEY"):
        return str(getattr(settings, "GROQ_API_KEY") or "").strip()
    return (os.getenv("GROQ_API_KEY") or "").strip()


def groq_model():
    """Return the Groq model name, defaulting to Llama 3.3 70B."""

    return (
        getattr(settings, "GROQ_MODEL", None)
        or os.getenv("GROQ_MODEL")
        or DEFAULT_GROQ_MODEL
    ).strip() or DEFAULT_GROQ_MODEL


def daily_turn_limit():
    """Per-user daily chat cap. Invalid env values fall back to 15."""

    raw = getattr(settings, "SENSEI_DAILY_TURN_LIMIT", None)
    if raw is None:
        raw = os.getenv("SENSEI_DAILY_TURN_LIMIT", DEFAULT_DAILY_TURN_LIMIT)
    try:
        limit = int(raw)
    except (TypeError, ValueError):
        limit = DEFAULT_DAILY_TURN_LIMIT
    return max(0, limit)


def turns_used_today(user):
    """Count this user's chat turns since local midnight."""

    start = timezone.make_aware(
        datetime.combine(timezone.localdate(), time.min)
    )
    return SenseiMessage.objects.filter(
        user=user,
        role=SenseiMessage.ROLE_USER,
        created_at__gte=start,
    ).count()


def turns_remaining(user):
    """How many Sensei chat turns this user still has today."""

    return max(0, daily_turn_limit() - turns_used_today(user))


def fallback_payload(kind="chat", user_text="", reason="offline"):
    """Deterministic Mitoshi JSON used whenever Groq cannot answer.

    kind is "chat", "judge", "capped", "anonymous", or
    "anonymous_capped". The reply stays in character so the HUD
    never shows a raw stack trace.
    """

    text = (user_text or "").strip()
    if kind == "busy":
        return {
            "reply": "The desk is busy, hunter. Try again in a minute.",
            "proposed_actions": [],
            "judgment_verdict": None,
            "confidence": 1.0,
            "reason": "Groq busy or rate-limited.",
        }

    if kind == "capped":
        return {
            "reply": (
                "The day's counsel is spent. Rest, hunter. "
                "Return tomorrow and we continue the path."
            ),
            "proposed_actions": [],
            "judgment_verdict": None,
            "confidence": 1.0,
            "reason": "Daily Sensei turn limit reached.",
        }

    if kind == "anonymous_capped":
        return {
            "reply": (
                "Your visitor counsel is spent, hunter. "
                "Register to continue training with me."
            ),
            "proposed_actions": [],
            "judgment_verdict": None,
            "confidence": 1.0,
            "reason": "Anonymous Sensei cap reached.",
        }

    if kind == "anonymous":
        snippet = text[:80] if text else "your training"
        return {
            "reply": (
                f"I hear you, hunter. {snippet} is noted. "
                "This is the Status Window, a cultivation mechanism. "
                "Use it to forge consistency in all things. Register to begin."
            ),
            "proposed_actions": [],
            "judgment_verdict": None,
            "confidence": 0.55,
            "reason": f"Deterministic anonymous fallback ({reason}).",
        }

    if kind == "judge":
        verdict, confidence, judge_reason = deterministic_verdict(text)
        replies = {
            "pass": (
                "Your proof holds. The System records a clear pass. "
                "Keep this standard."
            ),
            "partial": (
                "There is effort here, but the proof is incomplete. "
                "I mark this partial. Tighten the next report."
            ),
            "fail": (
                "This reflection does not meet the oath you made. "
                "The Penalty Zone opens until you complete the Recovery Quest."
            ),
        }
        return {
            "reply": replies[verdict],
            "proposed_actions": [],
            "judgment_verdict": verdict,
            "confidence": confidence,
            "reason": judge_reason,
        }

    proposed = []
    lowered = text.lower()
    if "quest" in lowered and ("create" in lowered or "add" in lowered or "new" in lowered):
        proposed.append({
            "type": "create_quest",
            "title": "Sensei drill",
            "duration_minutes": 30,
            "category": "essential",
        })

    snippet = text[:80] if text else "your training"
    return {
        "reply": (
            f"I hear you, hunter. {snippet} is noted. "
            "Name the next quest, or submit proof when the work is done."
        ),
        "proposed_actions": proposed,
        "judgment_verdict": None,
        "confidence": 0.55,
        "reason": f"Deterministic fallback ({reason}).",
    }


def deterministic_verdict(reflection_text):
    """Score a reflection without calling Groq.

    Short or evasive proof fails. Medium proof is partial.
    Detailed proof that names completion passes. Tests rely on
    these exact thresholds so offline judging stays stable.
    """

    text = (reflection_text or "").strip()
    lowered = text.lower()
    fail_markers = (
        "did not",
        "didn't",
        "skipped",
        "failed",
        "gave up",
        "no proof",
        "nothing done",
    )
    if len(text) < 24 or any(marker in lowered for marker in fail_markers):
        return "fail", 0.86, "Reflection is too thin or admits the work was not done."
    if len(text) >= 80 or "completed" in lowered or "finished" in lowered:
        return "pass", 0.8, "Reflection is detailed enough to accept as proof."
    return "partial", 0.7, "Reflection shows effort but not full proof."


def _extract_content(response_body):
    """Pull the assistant text out of a Groq chat-completions body."""

    data = json.loads(response_body)
    choices = data.get("choices") or []
    if not choices:
        raise ValueError("Groq response had no choices.")
    message = choices[0].get("message") or {}
    content = message.get("content")
    if not content:
        raise ValueError("Groq response had empty content.")
    return content


def _groq_payload(messages, max_tokens=None):
    """Build the Groq chat payload, including gpt-oss reasoning flags."""

    model = groq_model()
    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.6,
        "response_format": {"type": "json_object"},
    }
    if max_tokens:
        payload["max_tokens"] = int(max_tokens)
    if str(model).startswith("openai/gpt-oss"):
        payload["reasoning_effort"] = "low"
        payload["include_reasoning"] = False
    return payload


def _post_groq(api_key, payload):
    """POST one Groq payload and return the assistant content string."""

    request = urllib.request.Request(
        GROQ_CHAT_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": GROQ_USER_AGENT,
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        body = response.read().decode("utf-8")
    return _extract_content(body)


def call_groq(messages, max_tokens=None, user=None, kind="chat"):
    """POST messages to Groq and return the assistant content string.

    Raises on missing key, HTTP errors, timeouts, budget skips, and
    malformed bodies so the caller can switch to the fallback.
    A 400 json_validate_failed retries once with max_tokens doubled
    (cap 1200). A 429 is not retried; it pauses every Groq call.
    """

    from .budget import GroqSkipped, pause_groq, reserve_groq_call, retry_after_seconds

    api_key = groq_api_key()
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not set.")

    tokens = int(max_tokens) if max_tokens else None
    try:
        reserve_groq_call(user, messages, tokens, kind=kind)
    except GroqSkipped:
        raise

    payload = _groq_payload(messages, tokens)
    try:
        return _post_groq(api_key, payload)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            pause_groq(retry_after_seconds(exc))
            raise
        if (
            exc.code == 400
            and groq_error_code(exc) == "json_validate_failed"
            and tokens
        ):
            retry_tokens = min(JSON_RETRY_TOKEN_CAP, tokens * 2)
            if retry_tokens > tokens:
                try:
                    reserve_groq_call(user, messages, retry_tokens, kind=kind)
                except GroqSkipped:
                    raise
                try:
                    return _post_groq(api_key, _groq_payload(messages, retry_tokens))
                except urllib.error.HTTPError as retry_exc:
                    if retry_exc.code == 429:
                        pause_groq(retry_after_seconds(retry_exc))
                    raise
        raise


def signed_in_max_tokens():
    """Signed-in chat budget. Settings may raise this; the floor stays 700."""

    raw = getattr(settings, "SENSEI_CHAT_MAX_TOKENS", SIGNED_IN_TOKEN_FLOOR)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = SIGNED_IN_TOKEN_FLOOR
    return max(SIGNED_IN_TOKEN_FLOOR, value)


def anonymous_max_tokens():
    """Anonymous chat budget. Settings may raise this; the floor stays 500."""

    raw = getattr(settings, "SENSEI_ANON_MAX_TOKENS", ANON_TOKEN_FLOOR)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = ANON_TOKEN_FLOOR
    return max(ANON_TOKEN_FLOOR, value)


def complete(user, messages, user_text="", kind="chat"):
    """Return raw assistant text, using fallback when Groq cannot run.

    Enforces the daily turn cap before any network call. The
    returned string is still untrusted: services.py must parse
    and validate it before any database write.
    """

    if kind == "chat" and turns_remaining(user) <= 0:
        return json.dumps(fallback_payload(kind="capped", user_text=user_text))

    if not groq_api_key():
        return json.dumps(
            fallback_payload(kind=kind, user_text=user_text, reason="no-api-key")
        )

    try:
        return call_groq(
            messages,
            max_tokens=signed_in_max_tokens(),
            user=user,
            kind=kind,
        )
    except urllib.error.HTTPError as exc:
        _log_groq_failure(exc)
        if kind == "chat":
            return _chat_fallback_json(user_text, mode="signed_in")
        reason = "rate-limited" if exc.code == 429 else f"http-{exc.code}"
        return json.dumps(
            fallback_payload(kind=kind, user_text=user_text, reason=reason)
        )
    except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError, OSError) as exc:
        _log_groq_failure(exc)
        if kind == "chat":
            return _chat_fallback_json(user_text, mode="signed_in")
        return json.dumps(
            fallback_payload(kind=kind, user_text=user_text, reason="error")
        )


def complete_briefing(messages, fallback_text="", user=None):
    """One Groq call for the morning focus line. Does not spend chat turns.

    Missing key, HTTP errors, and timeouts return the supplied
    fallback JSON so the briefing can still open offline.
    """

    fallback = json.dumps({"focus": fallback_text or ""})
    if not groq_api_key():
        return fallback

    try:
        return call_groq(
            messages,
            max_tokens=BRIEFING_MAX_TOKENS,
            user=user,
            kind="briefing",
        )
    except urllib.error.HTTPError as exc:
        _log_groq_failure(exc)
        return fallback
    except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError, OSError) as exc:
        _log_groq_failure(exc)
        return fallback


def complete_reckoning(messages, fallback_text="", user=None):
    """One Groq call for The Reckoning. Does not spend chat turns.

    Missing key, HTTP errors, and timeouts return the supplied
    fallback JSON so the weekly card still closes offline.
    """

    fallback = json.dumps({"reply": fallback_text or ""})
    if not groq_api_key():
        return fallback

    try:
        return call_groq(messages, max_tokens=120, user=user, kind="reckoning")
    except urllib.error.HTTPError as exc:
        _log_groq_failure(exc)
        return fallback
    except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError, OSError) as exc:
        _log_groq_failure(exc)
        return fallback


def complete_thoth(messages, fallback_text="", user=None):
    """One Groq call for a Thoth verdict. Does not spend Sensei chat turns.

    Missing key, HTTP errors, and timeouts return the supplied
    fallback JSON so the audience can still open offline.
    """

    fallback = json.dumps({"verdict": fallback_text or ""})
    if not groq_api_key():
        return fallback

    try:
        return call_groq(
            messages,
            max_tokens=THOTH_MAX_TOKENS,
            user=user,
            kind="thoth",
        )
    except urllib.error.HTTPError as exc:
        _log_groq_failure(exc)
        return fallback
    except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError, OSError) as exc:
        _log_groq_failure(exc)
        return fallback


def complete_anonymous(messages, user_text=""):
    """Anonymous Groq call with a short token cap and in-character fallback.

    Caps are enforced by the caller before this runs. The returned
    string is still untrusted and must be parsed before display.
    """

    if not groq_api_key():
        return json.dumps(
            fallback_payload(kind="anonymous", user_text=user_text, reason="no-api-key")
        )

    try:
        return call_groq(
            messages,
            max_tokens=anonymous_max_tokens(),
            user=None,
            kind="anonymous",
        )
    except urllib.error.HTTPError as exc:
        _log_groq_failure(exc)
        return _chat_fallback_json(user_text, mode="anonymous")
    except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError, OSError) as exc:
        _log_groq_failure(exc)
        return _chat_fallback_json(user_text, mode="anonymous")
