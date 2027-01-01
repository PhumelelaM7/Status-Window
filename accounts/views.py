from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import requires_csrf_token
from django.views.decorators.http import require_http_methods

from goals.models import Goal
from quests.models import DaySchedule, Quest
from quests.scheduling import essential_streak_for, highest_essential_streak_for
from quests.workouts import workout_streak_for

from .export import build_user_export, delete_user_account
from .forms import (
    AccountEmailForm,
    DeleteAccountForm,
    DisplayNameForm,
    RestDaysForm,
    SignUpForm,
)
from .legal import LEGAL_CONSENT_VERSION, LEGAL_LAST_UPDATED, LEGAL_OPERATOR


@never_cache
@require_http_methods(["GET", "POST"])
def signup(request):
    """Show a signup form, and log the user in immediately on success."""

    if request.method == "POST":
        form = SignUpForm(request.POST)

        if form.is_valid():
            # .save() creates the actual User account. This also
            # triggers our post_save signal, which creates a Profile.
            user = form.save()
            profile = user.profile
            profile.terms_consent_at = timezone.now()
            profile.terms_consent_version = LEGAL_CONSENT_VERSION
            profile.save(update_fields=["terms_consent_at", "terms_consent_version"])

            # Log the new user in right away, rather than making
            # them log in again immediately after signing up.
            login(request, user)

            return redirect("sensei_hud")
    else:
        form = SignUpForm()

    return render(request, "accounts/signup.html", {"form": form})


@login_required
def profile(request):
    """Show this user's stats and let them change their display name.

    POST saves only display_name on the existing Profile, then
    redirects so a refresh does not resubmit the form. Every
    queryset is filtered by request.user.
    """

    # OneToOne from User; created automatically on signup.
    user_profile = request.user.profile

    rest_form = RestDaysForm(
        initial={"rest_days": [str(day) for day in sorted(user_profile.rest_weekday_set())]}
    )
    email_form = AccountEmailForm(request.user)

    if request.method == "POST":
        if request.POST.get("save_rest_days"):
            rest_form = RestDaysForm(request.POST)
            form = DisplayNameForm(instance=user_profile)
            if rest_form.is_valid():
                user_profile.rest_days = rest_form.cleaned_rest_days()
                user_profile.save(update_fields=["rest_days"])
                return redirect("profile")
        elif request.POST.get("save_email"):
            email_form = AccountEmailForm(request.user, request.POST)
            form = DisplayNameForm(instance=user_profile)
            if email_form.is_valid():
                request.user.email = email_form.cleaned_data["email"]
                request.user.save(update_fields=["email"])
                return redirect("profile")
        else:
            form = DisplayNameForm(request.POST, instance=user_profile)
            if form.is_valid():
                # instance= writes onto the existing row, not a new Profile.
                form.save()
                return redirect("profile")
    else:
        form = DisplayNameForm(instance=user_profile)

    # Completed quests and goals, this user only.
    quests_completed = Quest.objects.filter(
        user=request.user, is_completed=True
    ).count()
    goals_completed = Goal.objects.filter(
        user=request.user, is_completed=True
    ).count()

    days_cleared = DaySchedule.objects.filter(
        user=request.user, is_cleared=True
    ).count()
    # Current streak follows Essential completion, matching Today.
    streak = essential_streak_for(request.user, timezone.localdate())
    highest_streak = highest_essential_streak_for(request.user, timezone.localdate())
    workout_streak = workout_streak_for(request.user, timezone.localdate())

    # Active goals only — completed or inactive goals stay off this list.
    active_goals = Goal.objects.filter(
        user=request.user, is_active=True, is_completed=False
    ).order_by("end_date", "title")

    display_name = user_profile.display_name or request.user.username
    from sensei.thoth import hall_unlocked, latest_title

    context = {
        "profile": user_profile,
        "form": form,
        "rest_form": rest_form,
        "email_form": email_form,
        "display_name": display_name,
        "hunter_title": latest_title(request.user),
        "hall_of_thoth": hall_unlocked(request.user),
        "quests_completed": quests_completed,
        "goals_completed": goals_completed,
        "days_cleared": days_cleared,
        "streak": streak,
        "workout_streak": workout_streak,
        "highest_streak": highest_streak,
        "active_goals": active_goals,
        "date_joined": request.user.date_joined,
    }
    return render(request, "accounts/profile.html", context)


@login_required
@require_http_methods(["GET"])
def export_account(request):
    """Download this hunter's data as JSON."""

    payload = build_user_export(request.user)
    response = JsonResponse(payload, json_dumps_params={"indent": 2})
    filename = f"status-window-{request.user.username}.json"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "no-store"
    return response


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def delete_account(request):
    """Confirm password and typed DELETE, then remove the account."""

    if request.method == "POST":
        form = DeleteAccountForm(request.user, request.POST)
        if form.is_valid():
            delete_user_account(request.user)
            logout(request)
            return redirect("account_deleted")
    else:
        form = DeleteAccountForm(request.user)

    return render(request, "accounts/delete_account.html", {"form": form})


@never_cache
def account_deleted(request):
    """Goodbye page shown after a successful deletion."""

    return render(request, "accounts/account_deleted.html")


@never_cache
def privacy(request):
    """POPIA privacy notice in the app theme."""

    return render(
        request,
        "legal/privacy.html",
        {
            "legal_last_updated": LEGAL_LAST_UPDATED,
            "legal_operator": LEGAL_OPERATOR,
        },
    )


@never_cache
def terms(request):
    """Terms of use in the app theme."""

    return render(
        request,
        "legal/terms.html",
        {
            "legal_last_updated": LEGAL_LAST_UPDATED,
            "legal_operator": LEGAL_OPERATOR,
        },
    )


@never_cache
@requires_csrf_token
def csrf_failure(request, reason=""):
    """Themed CSRF failure page. Tell the hunter to refresh and retry."""

    return render(
        request,
        "csrf_failure.html",
        status=403,
    )
