"""The Reckoning: a weekly reflection that opens on Sunday local time.

Three questions, one at a time. Honest misses still earn the XP.
Mitoshi answers with Groq when it can, otherwise a fixed fallback.
"""

import json
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from .client import complete_reckoning
from .guardrails import apply_output_guardrails
from .models import WeeklyReckoning
from .persona import PERSONA_VERSION
from .services import award_progress, rank_progress_frozen


RECKONING_XP = 15
MIN_ANSWER_CHARS = 20
SESSION_KEY = "weekly_reckoning_draft"

QUESTIONS = (
    "Where did you make excuses this week?",
    "What did you avoid that you knew you should do?",
    "What will you do differently next week?",
)

FALLBACK_HONEST = (
    "You named the miss. Honesty holds. Next week, do the work you named."
)
FALLBACK_DIRECT = (
    "The week is on the record. Cut the excuse. Do the next hard thing."
)

HONESTY_MARKERS = (
    "missed",
    "skipped",
    "didn't",
    "did not",
    "failed",
    "excuse",
    "avoided",
    "gave up",
    "lied",
)


def most_recent_sunday(day=None):
    """Sunday that opened the current reckoning window."""

    day = day or timezone.localdate()
    days_since_sunday = (day.weekday() + 1) % 7
    return day - timedelta(days=days_since_sunday)


def reckoning_iso_key(day=None):
    """ISO year and week of the Sunday that opened this window."""

    sunday = most_recent_sunday(day)
    iso = sunday.isocalendar()
    return iso.year, iso.week, sunday


def reckoning_window_open(day=None):
    """True from Sunday through the following Saturday."""

    day = day or timezone.localdate()
    return most_recent_sunday(day) <= day


def existing_reckoning(user, day=None):
    """This hunter's reckoning for the current window, if any."""

    iso_year, iso_week, _sunday = reckoning_iso_key(day)
    return WeeklyReckoning.objects.filter(
        user=user,
        iso_year=iso_year,
        iso_week=iso_week,
    ).first()


def admits_miss_honestly(*answers):
    """True when the hunter names a miss, skip, or excuse in plain words."""

    blob = " ".join(str(part or "") for part in answers).lower()
    return any(marker in blob for marker in HONESTY_MARKERS)


def fallback_reply(excuses, avoided, differently):
    """Deterministic Mitoshi line when Groq cannot answer."""

    if admits_miss_honestly(excuses, avoided, differently):
        return FALLBACK_HONEST
    return FALLBACK_DIRECT


def _sanitize_reply(text, fallback):
    """Keep a short in-character line. Guardrails may force the fallback."""

    cleaned = " ".join((text or "").split())
    if not cleaned:
        return fallback, True
    safe, failed = apply_output_guardrails(cleaned, mode="signed_in")
    if failed or not safe:
        return fallback, True
    if safe == fallback:
        return fallback, True
    if len(safe) > 280:
        safe = safe[:277].rstrip() + "..."
    return safe, False


def parse_reckoning_payload(raw, fallback):
    """Read a Groq or fallback JSON body into a safe reply."""

    try:
        data = json.loads(raw or "")
    except (TypeError, json.JSONDecodeError):
        return fallback, True
    if not isinstance(data, dict):
        return fallback, True
    text = data.get("reply") or data.get("focus") or ""
    return _sanitize_reply(text, fallback)


def build_reckoning_messages(excuses, avoided, differently):
    """Prompt for one short Reckoning response."""

    honest = admits_miss_honestly(excuses, avoided, differently)
    honesty_line = (
        "The hunter admitted misses honestly. Praise the honesty. Do not shame."
        if honest
        else "Be direct about excuses. Short sentences. No coddling. Never shame."
    )
    system = (
        f"Persona version: {PERSONA_VERSION}. "
        "You are Mitoshi Sensei. Address the hunter as hunter. "
        "Use 1 or 2 short sentences. No emojis. No em dashes. "
        "Respect pain signals and rest days. Praise honesty. Never shame. "
        "Return ONLY JSON of the form {\"reply\": str}."
    )
    user_msg = (
        f"{honesty_line} "
        f"Excuses: {excuses} Avoided: {avoided} Differently: {differently}"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user_msg},
    ]


def draft_from_session(session):
    """Current in-progress answers, or a fresh draft."""

    draft = session.get(SESSION_KEY) or {}
    answers = list(draft.get("answers") or [])
    step = int(draft.get("step") or 0)
    if step < 0:
        step = 0
    if step > len(QUESTIONS):
        step = len(QUESTIONS)
    return {"step": step, "answers": answers}


def save_draft(session, draft):
    """Persist the one-at-a-time draft on the session."""

    session[SESSION_KEY] = {
        "step": int(draft.get("step") or 0),
        "answers": list(draft.get("answers") or []),
    }
    session.modified = True


def clear_draft(session):
    """Drop the in-progress draft after submit or when the window closes."""

    session.pop(SESSION_KEY, None)
    session.modified = True


def record_answer(session, text):
    """Store one answer. Returns (ok, error_message)."""

    cleaned = " ".join((text or "").split())
    if len(cleaned) < MIN_ANSWER_CHARS:
        return False, f"Write at least {MIN_ANSWER_CHARS} characters."
    draft = draft_from_session(session)
    if draft["step"] >= len(QUESTIONS):
        return False, "The Reckoning is already complete."
    answers = list(draft["answers"])
    if len(answers) > draft["step"]:
        answers[draft["step"]] = cleaned
    else:
        answers.append(cleaned)
    draft["answers"] = answers
    draft["step"] = draft["step"] + 1
    save_draft(session, draft)
    return True, ""


def hud_context(user, session, day=None):
    """Sensei-page card, current question, and past reckonings."""

    day = day or timezone.localdate()
    past = list(
        WeeklyReckoning.objects.filter(user=user).order_by("-week_start", "-id")[:12]
    )
    current = existing_reckoning(user, day)
    show = reckoning_window_open(day) and current is None
    draft = draft_from_session(session) if show else {"step": 0, "answers": []}
    question = None
    question_index = 0
    if show and draft["step"] < len(QUESTIONS):
        question_index = draft["step"]
        question = QUESTIONS[question_index]
    return {
        "show_reckoning": show,
        "reckoning_complete": current,
        "reckoning_question": question,
        "reckoning_step": question_index + 1 if question else len(QUESTIONS),
        "reckoning_total": len(QUESTIONS),
        "reckoning_ready_to_submit": show and draft["step"] >= len(QUESTIONS),
        "reckoning_answers": draft["answers"],
        "past_reckonings": past,
        "reckoning_min_chars": MIN_ANSWER_CHARS,
    }


def submit_reckoning(user, session, day=None):
    """Store the week, award +15 XP once, and keep honesty unpunished."""

    day = day or timezone.localdate()
    if not reckoning_window_open(day):
        return None, "The Reckoning opens on Sunday."
    if existing_reckoning(user, day) is not None:
        return existing_reckoning(user, day), ""
    draft = draft_from_session(session)
    answers = list(draft.get("answers") or [])
    if len(answers) < len(QUESTIONS) or any(
        len(str(item or "").strip()) < MIN_ANSWER_CHARS for item in answers
    ):
        return None, f"Answer all three questions with at least {MIN_ANSWER_CHARS} characters."

    excuses, avoided, differently = answers[:3]
    fallback = fallback_reply(excuses, avoided, differently)
    honest = admits_miss_honestly(excuses, avoided, differently)
    raw = complete_reckoning(
        build_reckoning_messages(excuses, avoided, differently),
        fallback_text=fallback,
        user=user,
    )
    reply, used_fallback = parse_reckoning_payload(raw, fallback)
    iso_year, iso_week, sunday = reckoning_iso_key(day)

    try:
        with transaction.atomic():
            row = WeeklyReckoning.objects.create(
                user=user,
                iso_year=iso_year,
                iso_week=iso_week,
                week_start=sunday,
                excuses_text=excuses,
                avoided_text=avoided,
                differently_text=differently,
                mitoshi_reply=reply,
                used_fallback=used_fallback,
                honesty_acknowledged=honest,
                xp_awarded=0,
            )
            award_progress(user, xp=RECKONING_XP)
            awarded = 0 if rank_progress_frozen(user) else RECKONING_XP
            row.xp_awarded = awarded or RECKONING_XP
            row.save(update_fields=["xp_awarded"])
    except IntegrityError:
        row = existing_reckoning(user, day)
        clear_draft(session)
        return row, ""

    clear_draft(session)
    return row, ""
