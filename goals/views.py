"""Views for the goals app: listing, creating, viewing, completing,
and unlinking quests from goals — all scoped to the logged-in user.
"""

from django.contrib import messages
from django.http import FileResponse, Http404
from django.shortcuts import render, get_object_or_404, redirect
from django.utils import timezone
from .models import Goal, GoalCompletionReport
from .forms import GoalCompletionReportForm, GoalForm
from .deadlines import compute_countdown
from .completion import partial_cooldown_message, precheck_report
from sensei.unlocks import FEATURE_GOALS, require_feature


def _goal_detail_context(goal):
    """Shared context for the goal detail page."""

    quests = goal.quests.all().order_by("scheduled_date", "start_time")
    countdown = compute_countdown(goal.end_date, timezone.localdate())
    reports = goal.completion_reports.all()
    return {
        "goal": goal,
        "quests": quests,
        "countdown": countdown,
        "reports": reports,
        "cooldown_message": partial_cooldown_message(goal),
        "precheck_message": None if goal.is_completed else precheck_report(goal),
    }


@require_feature(FEATURE_GOALS)
def goal_list(request):
    """Show the logged-in user's goals, split by short/long-term."""

    # Only this user's goals — never show another account's data
    goals = Goal.objects.filter(user=request.user).order_by(
        "-created_at"
    )

    context = {
        "goals": goals,
    }

    return render(request, "goals/goal_list.html", context)


@require_feature(FEATURE_GOALS)
def goal_detail(request, goal_id):
    """Show one goal's details plus every quest linked to it.

    get_object_or_404 with user=request.user ensures a user can
    never view (or guess the URL to) another account's goal.
    """

    goal = get_object_or_404(Goal, id=goal_id, user=request.user)
    return render(request, "goals/goal_detail.html", _goal_detail_context(goal))


@require_feature(FEATURE_GOALS)
def add_goal(request):
    """Show a form to add a new goal, and save it on submission."""

    if request.method == "POST":
        form = GoalForm(request.POST)

        if form.is_valid():
            # Don't save yet — commit=False gives us the Goal
            # object so we can assign ownership before writing it
            goal = form.save(commit=False)
            goal.user = request.user
            goal.save()

            return redirect("goal_list")
    else:
        form = GoalForm()

    return render(request, "goals/add_goal.html", {"form": form})


@require_feature(FEATURE_GOALS)
def edit_goal(request, goal_id):
    """Edit an existing goal, including the major-goal flag."""

    goal = get_object_or_404(Goal, id=goal_id, user=request.user)
    if request.method == "POST":
        form = GoalForm(request.POST, instance=goal)
        if form.is_valid():
            form.save()
            return redirect("goal_detail", goal_id=goal.id)
    else:
        form = GoalForm(instance=goal)
    return render(
        request,
        "goals/edit_goal.html",
        {"form": form, "goal": goal},
    )


@require_feature(FEATURE_GOALS)
def report_goal_complete(request, goal_id):
    """Open the Report to Mitoshi form. Completing a goal is earned here."""

    goal = get_object_or_404(Goal, id=goal_id, user=request.user)
    if goal.is_completed:
        return redirect("goal_detail", goal_id=goal.id)

    block = precheck_report(goal) or partial_cooldown_message(goal)
    form = GoalCompletionReportForm()

    if request.method == "POST":
        form = GoalCompletionReportForm(request.POST, request.FILES)
        if block:
            messages.error(request, block)
            return render(
                request,
                "goals/report_goal.html",
                {
                    "goal": goal,
                    "form": form,
                    "block_message": block,
                },
            )
        if form.is_valid():
            proof_image = form.cleaned_data.get("proof_image")
            proof_url = form.cleaned_data.get("proof_url") or ""
            if proof_image is not None:
                ext = getattr(proof_image, "proof_extension", "") or ""
                if ext:
                    proof_image.name = f"proof{ext}"
            if goal.is_major and not proof_image and not proof_url:
                form.add_error(
                    None,
                    "Major goals require proof: upload an image and/or add a URL.",
                )
            else:
                from sensei.services import judge_goal_completion

                result = judge_goal_completion(
                    request.user,
                    goal,
                    form.cleaned_data["text"],
                    proof_image=proof_image,
                    proof_url=proof_url,
                    honesty=form.cleaned_data.get("honesty"),
                )
                report = GoalCompletionReport.objects.get(id=result["report_id"])
                if (
                    result["verdict"] == GoalCompletionReport.VERDICT_PASS
                    and result.get("proof_present")
                ):
                    if result["audience_id"] and result["audience_unseen"]:
                        return redirect(
                            "thoth_audience", audience_id=result["audience_id"]
                        )
                    return redirect("goal_detail", goal_id=goal.id)
                return render(
                    request,
                    "goals/report_verdict.html",
                    {
                        "goal": goal,
                        "report": report,
                        "result": result,
                    },
                )

    return render(
        request,
        "goals/report_goal.html",
        {
            "goal": goal,
            "form": form,
            "block_message": block,
        },
    )


@require_feature(FEATURE_GOALS)
def toggle_goal_complete(request, goal_id):
    """Undo a completed goal, or send an open goal to Report to Mitoshi.

    Tapping Complete no longer marks the goal done. Un-completing
    still reverses the 50 points and GOAL_COMPLETE_XP.
    """

    goal = get_object_or_404(Goal, id=goal_id, user=request.user)

    if not goal.is_completed:
        return redirect("report_goal_complete", goal_id=goal.id)

    if request.method != "POST":
        return redirect("goal_detail", goal_id=goal.id)

    goal.is_completed = False
    goal.is_active = True
    goal.save(update_fields=["is_completed", "is_active"])

    from sensei.services import GOAL_COMPLETE_XP, award_progress

    request.user.profile.adjust_points(-50)
    bonus = 0
    last_pass = (
        goal.completion_reports.filter(verdict=GoalCompletionReport.VERDICT_PASS)
        .order_by("-created_at", "-id")
        .first()
    )
    if last_pass:
        bonus = last_pass.proof_bonus_xp or 0
    award_progress(request.user, xp=-(GOAL_COMPLETE_XP + bonus))
    return redirect("goal_detail", goal_id=goal.id)


@require_feature(FEATURE_GOALS)
def proof_image(request, report_id):
    """Stream a proof file only to the hunter who uploaded it.

    Other accounts get 404 so a guessed id cannot confirm the file
    exists. Anonymous visitors are sent to login by require_feature.
    """

    report = get_object_or_404(
        GoalCompletionReport,
        id=report_id,
        user=request.user,
    )
    if not report.proof_image:
        raise Http404("Proof image not found.")
    try:
        handle = report.proof_image.open("rb")
    except (FileNotFoundError, OSError, ValueError) as exc:
        raise Http404("Proof image not found.") from exc

    from .proof import CONTENT_TYPES, sniff_image_kind

    header = handle.read(16)
    handle.seek(0)
    kind = sniff_image_kind(header) or "jpeg"
    response = FileResponse(handle, content_type=CONTENT_TYPES[kind])
    response["Content-Disposition"] = f'inline; filename="proof-{report.id}"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@require_feature(FEATURE_GOALS)
def proof_archive(request):
    """List this hunter's reports that include proof, newest first."""

    reports = (
        GoalCompletionReport.objects.filter(user=request.user)
        .select_related("goal")
        .order_by("-created_at", "-id")
    )
    proof_reports = [row for row in reports if row.proof_present]
    return render(
        request,
        "goals/proof_archive.html",
        {"reports": proof_reports},
    )
