"""HTTP endpoints for the Mitoshi Sensei HUD and JSON APIs."""

import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_POST

from goals.models import Goal
from quests.models import Quest

from .client import turns_remaining
from .models import GoalJudgment, SenseiMessage
from .services import (
    SenseiValidationError,
    chat_with_sensei,
    complete_recovery_quest,
    get_active_restriction,
    judge_target,
    status_payload,
)
from .anonymous import (
    anonymous_thread,
    anonymous_turns_remaining,
    chat_anonymous,
)
from .mind import (
    add_mind_training_quest,
    complete_mind_training,
    mind_training_context,
)
from .persona import CULTIVATION_LINE
from .unlocks import (
    FEATURE_MIND_TRAINING,
    evaluate_unlocks,
    feature_unlocked,
    lock_message_for,
    unlock_progress,
)
from .intro import should_show_intro
from .models import ThothAudience
from .thoth import MITOSHI_HANDOFF, hall_unlocked, mark_audience_seen
from .welcome import welcome_context
from .models import SupportTicket, WaitlistSignup
from .onboarding import (
    accept_plan,
    adjust_plan,
    intake_context,
    redo_intake,
    save_answer,
    skip_intake,
)
from .reckoning import hud_context as reckoning_hud_context
from .reckoning import record_answer, submit_reckoning
from .briefing import SESSION_BRIEFING_CONTINUE, apply_essential_pick


def _wants_json(request):
    """True when the client asked for JSON rather than an HTML redirect."""

    accept = request.headers.get("Accept", "")
    content = request.headers.get("Content-Type", "")
    return (
        "application/json" in accept
        or "application/json" in content
        or request.headers.get("X-Requested-With") == "XMLHttpRequest"
    )


def _read_payload(request):
    """Read JSON body or form POST into a plain dict."""

    content = request.headers.get("Content-Type", "")
    if "application/json" in content:
        try:
            data = json.loads(request.body.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SenseiValidationError("Request body was not valid JSON.") from exc
        if not isinstance(data, dict):
            raise SenseiValidationError("JSON body must be an object.")
        return data
    return request.POST.dict()


@require_GET
def sensei_welcome(request):
    """Logged-out Mitoshi welcome with live chat and register actions."""

    if request.user.is_authenticated:
        return redirect("sensei_hud")
    context = welcome_context(
        thread=anonymous_thread(request),
        turns_remaining=anonymous_turns_remaining(request),
    )
    context["show_intro"] = should_show_intro(request)
    return render(request, "sensei/welcome.html", context)


@require_POST
def sensei_welcome_chat(request):
    """Anonymous chat. CSRF stays on. Caps and fallback stay deterministic."""

    if request.user.is_authenticated:
        return redirect("sensei_hud")

    try:
        payload = _read_payload(request)
        chat_anonymous(
            request,
            payload.get("message") or payload.get("content") or "",
        )
    except SenseiValidationError as exc:
        if _wants_json(request):
            return JsonResponse({"error": str(exc)}, status=400)
        messages.error(request, str(exc))
        return redirect("sensei_welcome")

    if _wants_json(request):
        return JsonResponse(
            {
                "reply": anonymous_thread(request)[-1]["content"]
                if anonymous_thread(request)
                else "",
                "turns_remaining": anonymous_turns_remaining(request),
            }
        )
    return redirect("sensei_welcome")


@login_required
@require_GET
def sensei_hud(request):
    """Render the Mitoshi Sensei HUD: chat, judgment form, Penalty Zone."""

    restriction = get_active_restriction(request.user)
    profile = request.user.profile
    evaluate_unlocks(request.user)
    thread = SenseiMessage.objects.filter(user=request.user).order_by("created_at", "id")
    quests = Quest.objects.filter(user=request.user).order_by("-scheduled_date", "order")[:40]
    goals = Goal.objects.filter(user=request.user, is_active=True).order_by("title")
    latest_judgment = (
        GoalJudgment.objects.filter(user=request.user).order_by("-created_at").first()
    )
    return render(
        request,
        "sensei/hud.html",
        {
            "profile": profile,
            "thread": thread,
            "quests": quests,
            "goals": goals,
            "restriction": restriction,
            "turns_remaining": turns_remaining(request.user),
            "latest_judgment": latest_judgment,
            "unlock_progress": unlock_progress(request.user),
            "cultivation_line": CULTIVATION_LINE,
            **mind_training_context(request.user),
            **intake_context(request.user),
            **reckoning_hud_context(request.user, request.session),
        },
    )


@login_required
@require_POST
def sensei_chat(request):
    """Send a message to Mitoshi. JSON and form POST are both accepted."""

    try:
        payload = _read_payload(request)
        confirm_action = payload.get("confirm_action") or payload.get("apply_action")
        if isinstance(confirm_action, str) and confirm_action.strip():
            confirm_action = json.loads(confirm_action)
        result = chat_with_sensei(
            request.user,
            payload.get("message") or payload.get("content") or "",
            confirm_action=confirm_action or None,
        )
    except (SenseiValidationError, json.JSONDecodeError) as exc:
        if _wants_json(request):
            return JsonResponse({"error": str(exc)}, status=400)
        messages.error(request, str(exc))
        return redirect("sensei_hud")

    if _wants_json(request):
        return JsonResponse(result)

    messages.success(request, result["reply"])
    return redirect("sensei_hud")


@login_required
@require_POST
def sensei_judge(request):
    """Judge a quest or goal reflection and apply pass/partial/fail outcomes."""

    try:
        payload = _read_payload(request)
        quest_id = payload.get("quest_id") or None
        goal_id = payload.get("goal_id") or None
        result = judge_target(
            request.user,
            payload.get("reflection_text") or payload.get("reflection") or "",
            quest_id=quest_id,
            goal_id=goal_id,
        )
    except SenseiValidationError as exc:
        if _wants_json(request):
            return JsonResponse({"error": str(exc)}, status=400)
        messages.error(request, str(exc))
        return redirect("sensei_hud")

    if _wants_json(request):
        return JsonResponse(result)

    if result["verdict"] == "fail":
        messages.error(
            request,
            f"[ PENALTY ZONE ] {result['reply']} {result['recovery_quest_title']}",
        )
    else:
        messages.success(
            request,
            f"Judgment: {result['verdict'].upper()} · +{result['points_delta']} points. {result['reply']}",
        )
    return redirect("sensei_hud")


@login_required
@require_GET
def sensei_status(request):
    """JSON status: restriction, recovery quest, turns, and hunter stats."""

    return JsonResponse(status_payload(request.user))


@login_required
@require_POST
def sensei_recover(request):
    """Complete the mandatory Recovery Quest and clear the Penalty Zone."""

    try:
        payload = _read_payload(request)
        restriction = complete_recovery_quest(
            request.user,
            proof_text=payload.get("proof_text") or payload.get("proof") or "",
        )
    except SenseiValidationError as exc:
        if _wants_json(request):
            return JsonResponse({"error": str(exc)}, status=400)
        messages.error(request, str(exc))
        return redirect("sensei_hud")

    result = {
        "cleared": True,
        "recovery_quest_completed": True,
        "penalty_tier": restriction.penalty_tier,
        "restriction_active": False,
    }
    if _wants_json(request):
        return JsonResponse(result)

    messages.success(request, "Recovery Quest complete. The Penalty Zone is closed.")
    return redirect("sensei_hud")


@login_required
@require_GET
def thoth_audience(request, audience_id):
    """Show one audience. Other hunters receive 404, never a redirect."""

    audience = ThothAudience.objects.filter(
        id=audience_id, user=request.user
    ).first()
    if audience is None:
        from django.http import Http404

        raise Http404("Audience not found.")
    proof_bonus_xp = 0
    if audience.goal_id:
        last_pass = (
            audience.goal.completion_reports.filter(verdict="pass")
            .order_by("-created_at", "-id")
            .first()
        )
        if last_pass:
            proof_bonus_xp = last_pass.proof_bonus_xp or 0
    return render(
        request,
        "sensei/thoth_audience.html",
        {
            "audience": audience,
            "mitoshi_handoff": MITOSHI_HANDOFF,
            "play_entrance": not audience.seen,
            "proof_bonus_xp": proof_bonus_xp,
        },
    )


@login_required
@require_POST
def thoth_accept(request, audience_id):
    """Mark the decree accepted and return the hunter to Mitoshi."""

    audience = ThothAudience.objects.filter(
        id=audience_id, user=request.user
    ).first()
    if audience is None:
        from django.http import Http404

        raise Http404("Audience not found.")
    mark_audience_seen(audience)
    return redirect("sensei_hud")


@login_required
@require_GET
def thoth_hall(request):
    """List every audience this hunter has stood for."""

    if not hall_unlocked(request.user):
        return redirect("sensei_hud")
    audiences = ThothAudience.objects.filter(user=request.user)
    return render(
        request,
        "sensei/thoth_hall.html",
        {"audiences": audiences},
    )


def _mind_training_locked_response(request):
    """Send locked hunters back to the Sensei HUD."""

    messages.error(request, lock_message_for(FEATURE_MIND_TRAINING))
    return redirect("sensei_hud")


@login_required
@require_POST
def sensei_mind_complete(request):
    """Mark today's Mind Training drill done and store the recall score."""

    if not feature_unlocked(request.user, FEATURE_MIND_TRAINING):
        if _wants_json(request):
            return JsonResponse(
                {"error": lock_message_for(FEATURE_MIND_TRAINING)},
                status=403,
            )
        return _mind_training_locked_response(request)

    try:
        payload = _read_payload(request)
        completion = complete_mind_training(
            request.user,
            payload.get("score") or payload.get("recall_score") or "",
            drill_key=payload.get("drill_key") or None,
        )
    except SenseiValidationError as exc:
        if _wants_json(request):
            return JsonResponse({"error": str(exc)}, status=400)
        messages.error(request, str(exc))
        return redirect("sensei_hud")

    result = {
        "completed": True,
        "drill_key": completion.drill_key,
        "score": completion.score,
        "score_max": completion.score_max,
        "points_awarded": completion.points_awarded,
        "xp_awarded": completion.xp_awarded,
    }
    if _wants_json(request):
        return JsonResponse(result)

    xp_note = (
        f"+{completion.xp_awarded} XP"
        if completion.xp_awarded
        else "XP frozen in the Penalty Zone"
    )
    messages.success(
        request,
        (
            f"[ MIND TRAINING ] Score {completion.score}/{completion.score_max}. "
            f"+{completion.points_awarded} points · {xp_note}."
        ),
    )
    return redirect("sensei_hud")


@login_required
@require_POST
def sensei_mind_quest(request):
    """Add today's drill as an optional daily quest on Today."""

    if not feature_unlocked(request.user, FEATURE_MIND_TRAINING):
        if _wants_json(request):
            return JsonResponse(
                {"error": lock_message_for(FEATURE_MIND_TRAINING)},
                status=403,
            )
        return _mind_training_locked_response(request)

    try:
        quest, created = add_mind_training_quest(request.user)
    except SenseiValidationError as exc:
        if _wants_json(request):
            return JsonResponse({"error": str(exc)}, status=400)
        messages.error(request, str(exc))
        return redirect("sensei_hud")

    result = {
        "created": created,
        "quest_id": quest.id,
        "title": quest.title,
        "category": quest.category,
    }
    if _wants_json(request):
        return JsonResponse(result)

    if created:
        messages.success(request, f"[ SYSTEM ] Optional quest added: {quest.title}")
    else:
        messages.success(request, f"[ SYSTEM ] Optional quest already on Today: {quest.title}")
    return redirect("sensei_hud")


@require_GET
def support_form(request):
    """Simple support form linked from the ESCALATE handoff."""

    return render(
        request,
        "sensei/support.html",
        {"submitted": request.GET.get("sent") == "1"},
    )


@require_POST
def support_submit(request):
    """Store a SupportTicket. No email is sent."""

    topic = (request.POST.get("topic") or "").strip()[:80]
    message = (request.POST.get("message") or "").strip()
    if not topic or not message:
        messages.error(request, "Topic and message are required.")
        return redirect("sensei_support")
    SupportTicket.objects.create(
        user=request.user if request.user.is_authenticated else None,
        topic=topic,
        message=message[:4000],
    )
    messages.success(request, "The desk has your note.")
    return redirect("/sensei/support/?sent=1")


@require_GET
def waitlist_form(request):
    """Visitor updates sign-up. Registration stays the primary action."""

    if request.user.is_authenticated:
        return redirect("sensei_hud")
    return render(request, "sensei/waitlist.html")


@require_POST
def waitlist_submit(request):
    """Store a waitlist row only when consent is ticked. No email is sent."""

    if request.user.is_authenticated:
        return redirect("sensei_hud")
    first_name = (request.POST.get("first_name") or "").strip()[:80]
    email = (request.POST.get("email") or "").strip()
    consent = request.POST.get("consent") in {"1", "on", "true", "yes"}
    if not first_name or not email:
        messages.error(request, "First name and email are required.")
        return redirect("sensei_waitlist")
    if not consent:
        messages.error(request, "Consent is required to join the updates list.")
        return redirect("sensei_waitlist")
    WaitlistSignup.objects.create(
        first_name=first_name,
        email=email,
        consent=True,
    )
    messages.success(request, "You are on the updates list. Register when you are ready.")
    return redirect("sensei_welcome")


@login_required
@require_POST
def onboarding_answer(request):
    """Store one intake answer. One question per turn."""

    try:
        save_answer(request.user, request.POST.get("answer") or "")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("sensei_hud")


@login_required
@require_POST
def onboarding_skip(request):
    """Skip intake. Creates no quests."""

    skip_intake(request.user)
    return redirect("sensei_hud")


@login_required
@require_POST
def onboarding_accept(request):
    """Create the proposed quests and save rest days."""

    try:
        accept_plan(request.user)
        messages.success(request, "[ SYSTEM ] Starter plan accepted.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("sensei_hud")


@login_required
@require_POST
def onboarding_adjust(request):
    """Leave the proposal and return to the last intake question."""

    adjust_plan(request.user)
    return redirect("sensei_hud")


@login_required
@require_GET
def onboarding_redo(request):
    """Reset intake from settings so the hunter can answer again."""

    redo_intake(request.user)
    return redirect("sensei_hud")


@login_required
@require_POST
def reckoning_answer(request):
    """Store one Reckoning answer. Questions appear one at a time."""

    ok, error = record_answer(request.session, request.POST.get("answer") or "")
    if not ok:
        messages.error(request, error)
    return redirect("sensei_hud")


@login_required
@require_POST
def reckoning_submit(request):
    """Close the week, award XP once, and keep honest misses unpunished."""

    row, error = submit_reckoning(request.user, request.session)
    if error:
        messages.error(request, error)
    elif row is not None:
        messages.success(
            request,
            f"[ THE RECKONING ] {row.mitoshi_reply} +{row.xp_awarded} XP.",
        )
    return redirect("sensei_hud")


def _briefing_pick_redirect(request):
    """Return to the page that hosted the briefing, or Today."""

    nxt = (request.POST.get("next") or "").strip()
    if nxt.startswith("/") and not nxt.startswith("//"):
        return redirect(nxt)
    return redirect("today_schedule")


@login_required
@require_POST
def briefing_essential_pick(request):
    """Record Mitoshi's morning Essential pick, then continue the briefing."""

    skipped = (request.POST.get("skip") or "") == "1"
    apply_essential_pick(
        request.user,
        selected_ids=request.POST.getlist("essential_ids"),
        skipped=skipped,
    )
    request.session[SESSION_BRIEFING_CONTINUE] = True
    request.session.modified = True
    return _briefing_pick_redirect(request)
