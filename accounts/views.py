from django.shortcuts import render, redirect
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.utils import timezone

from quests.models import Quest, DaySchedule
from quests.scheduling import compute_streak, compute_highest_streak
from quests.workouts import workout_streak_for
from goals.models import Goal

from .forms import SignUpForm, DisplayNameForm, RestDaysForm


def signup(request):
    """Show a signup form, and log the user in immediately on success."""

    if request.method == "POST":
        form = SignUpForm(request.POST)

        if form.is_valid():
            # .save() creates the actual User account. This also
            # triggers our post_save signal, which creates a Profile.
            user = form.save()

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

    if request.method == "POST":
        if request.POST.get("save_rest_days"):
            rest_form = RestDaysForm(request.POST)
            form = DisplayNameForm(instance=user_profile)
            if rest_form.is_valid():
                user_profile.rest_days = rest_form.cleaned_rest_days()
                user_profile.save(update_fields=["rest_days"])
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

    # Same cleared-date set the day page uses, so the numbers match.
    cleared_dates = set(
        DaySchedule.objects.filter(
            user=request.user, is_cleared=True
        ).values_list("date", flat=True)
    )
    days_cleared = len(cleared_dates)
    # Current streak ends today. Highest is the longest run ever.
    streak = compute_streak(cleared_dates, timezone.localdate())
    highest_streak = compute_highest_streak(cleared_dates)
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