"""Logged-out Mitoshi chat with session and IP caps.

Anonymous counsel never writes UnlockState, Profile, Quest, or
Goal rows. Caps and fallbacks stay deterministic.
"""

from datetime import datetime, time

from django.conf import settings
from django.utils import timezone

from .client import complete_anonymous, fallback_payload
from .models import AnonymousCounselTurn
from .persona import build_chat_messages
from .services import SenseiValidationError, parse_sensei_json


SESSION_THREAD_KEY = "anon_mitoshi_thread"
SESSION_COUNT_KEY = "anon_mitoshi_turns"


def anon_session_limit():
    """Per-browser-session message cap."""

    raw = getattr(settings, "SENSEI_ANON_SESSION_LIMIT", 6)
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 6


def anon_ip_daily_limit():
    """Per-IP daily message cap."""

    raw = getattr(settings, "SENSEI_ANON_IP_DAILY_LIMIT", 20)
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 20


def anon_global_daily_limit():
    """Site-wide anonymous AI turns allowed since local midnight."""

    raw = getattr(settings, "SENSEI_ANON_GLOBAL_DAILY_LIMIT", 200)
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 200


def anon_max_input():
    """Maximum anonymous message length."""

    raw = getattr(settings, "SENSEI_ANON_MAX_INPUT", 280)
    try:
        return max(16, int(raw))
    except (TypeError, ValueError):
        return 280


def client_ip(request):
    """Client IP for caps and rate limits.

    REMOTE_ADDR is used unless DJANGO_TRUSTED_PROXY is on. Behind a
    trusted proxy (PythonAnywhere), prefer X-Real-IP, then the LAST
    X-Forwarded-For hop. The first X-Forwarded-For value is
    attacker-controlled and is never trusted.
    """

    remote = request.META.get("REMOTE_ADDR") or "0.0.0.0"
    if not getattr(settings, "DJANGO_TRUSTED_PROXY", False):
        return remote
    real_ip = (request.META.get("HTTP_X_REAL_IP") or "").strip()
    if real_ip:
        return real_ip
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        hops = [part.strip() for part in forwarded.split(",") if part.strip()]
        if hops:
            return hops[-1]
    return remote


def session_turns_used(request):
    """How many anonymous messages this session has already sent."""

    try:
        return int(request.session.get(SESSION_COUNT_KEY, 0) or 0)
    except (TypeError, ValueError):
        return 0


def ip_turns_used_today(ip_address):
    """How many anonymous messages this IP has sent since local midnight."""

    start = timezone.make_aware(
        datetime.combine(timezone.localdate(), time.min)
    )
    return AnonymousCounselTurn.objects.filter(
        ip_address=ip_address,
        created_at__gte=start,
    ).count()


def global_turns_used_today():
    """How many anonymous messages the whole site has sent today."""

    start = timezone.make_aware(
        datetime.combine(timezone.localdate(), time.min)
    )
    return AnonymousCounselTurn.objects.filter(created_at__gte=start).count()


def anonymous_capped(request):
    """True when the session, IP, or global daily cap is exhausted."""

    if session_turns_used(request) >= anon_session_limit():
        return True
    if ip_turns_used_today(client_ip(request)) >= anon_ip_daily_limit():
        return True
    return global_turns_used_today() >= anon_global_daily_limit()


def anonymous_turns_remaining(request):
    """Smaller of the leftover session, IP, and global allowances."""

    session_left = max(0, anon_session_limit() - session_turns_used(request))
    ip_left = max(0, anon_ip_daily_limit() - ip_turns_used_today(client_ip(request)))
    global_left = max(0, anon_global_daily_limit() - global_turns_used_today())
    return min(session_left, ip_left, global_left)


def anonymous_thread(request):
    """Return the session-stored welcome chat, oldest first."""

    thread = request.session.get(SESSION_THREAD_KEY) or []
    if not isinstance(thread, list):
        return []
    cleaned = []
    for row in thread:
        if not isinstance(row, dict):
            continue
        role = row.get("role")
        content = str(row.get("content") or "").strip()
        if role in {"user", "assistant"} and content:
            cleaned.append({"role": role, "content": content[:1000]})
    return cleaned


def _store_thread(request, thread):
    """Persist a short anonymous thread on the session."""

    request.session[SESSION_THREAD_KEY] = thread[-12:]
    request.session.modified = True


def chat_anonymous(request, user_text):
    """Answer one logged-out message. Never mutates hunter data."""

    text = (user_text or "").strip()
    if not text:
        raise SenseiValidationError("Message text is required.")
    if len(text) > anon_max_input():
        raise SenseiValidationError(
            f"Keep visitor messages under {anon_max_input()} characters."
        )

    thread = anonymous_thread(request)
    if anonymous_capped(request):
        payload = parse_sensei_json(
            fallback_payload(kind="anonymous_capped", user_text=text)
        )
        payload["capped"] = True
        payload["turns_remaining"] = 0
        thread.append({"role": "user", "content": text[: anon_max_input()]})
        thread.append({"role": "assistant", "content": payload["reply"]})
        _store_thread(request, thread)
        return payload

    from .client import groq_api_key
    from .receptionist import (
        deterministic_faq_reply,
        faq_payload,
        get_cached_faq,
        looks_like_escalation,
        looks_like_self_harm,
        prepare_chat_reply,
        redact_for_model,
        redact_messages,
        set_cached_faq,
        trim_history_turns,
    )

    if looks_like_self_harm(text) or looks_like_escalation(text):
        guarded = prepare_chat_reply("ESCALATE", text, mode="anonymous")
        payload = faq_payload(guarded["reply"], reason="escalate")
    else:
        cached = get_cached_faq("anonymous", text)
        if cached:
            payload = dict(cached)
        else:
            faq_reply = None
            if not groq_api_key():
                faq_reply = deterministic_faq_reply(text, mode="anonymous")
            if faq_reply:
                payload = faq_payload(faq_reply, reason="faq-facts")
            else:
                history = trim_history_turns(thread)
                messages = build_chat_messages(
                    "anonymous",
                    history=history,
                    unlock_step=None,
                    question=text,
                )
                raw = complete_anonymous(
                    redact_messages(
                        messages + [{"role": "user", "content": redact_for_model(text)}]
                    ),
                    user_text=text,
                )
                raw_text = (raw or "").strip()
                if raw_text.upper() == "ESCALATE":
                    guarded = prepare_chat_reply("ESCALATE", text, mode="anonymous")
                    payload = faq_payload(guarded["reply"], reason="escalate")
                else:
                    try:
                        payload = parse_sensei_json(raw)
                    except SenseiValidationError:
                        payload = parse_sensei_json(
                            fallback_payload(
                                kind="anonymous",
                                user_text=text,
                                reason="invalid-json",
                            )
                        )
                    guarded = prepare_chat_reply(
                        payload.get("reply") or "",
                        text,
                        mode="anonymous",
                    )
                    payload["reply"] = guarded["reply"]
                    if guarded["escalate"]:
                        payload["reason"] = "escalate"
            reply_text = (payload.get("reply") or "").lower()
            if payload.get("reason") != "escalate" and "try again in a minute" not in reply_text:
                payload["proposed_actions"] = []
                set_cached_faq("anonymous", text, payload)

    # Anonymous chat cannot propose mutations or judgments.
    payload["proposed_actions"] = []
    payload["judgment_verdict"] = None
    payload["capped"] = False

    if not request.session.session_key:
        request.session.save()
    AnonymousCounselTurn.objects.create(
        ip_address=client_ip(request),
        session_key=request.session.session_key or "",
    )
    request.session[SESSION_COUNT_KEY] = session_turns_used(request) + 1
    thread.append({"role": "user", "content": text[: anon_max_input()]})
    thread.append({"role": "assistant", "content": payload["reply"][:1000]})
    _store_thread(request, thread)
    payload["turns_remaining"] = anonymous_turns_remaining(request)
    return payload
