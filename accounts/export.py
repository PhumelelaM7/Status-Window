"""JSON export and full account deletion for one hunter."""

from django.contrib.auth.models import User
from django.utils import timezone

from goals.models import Goal, GoalCompletionReport
from quests.models import DaySchedule, HardThingFirstAward, OneMoreSet, Quest
from sensei.models import (
    GoalJudgment,
    MindTrainingCompletion,
    MorningBriefing,
    OnboardingProfile,
    RestrictionState,
    SenseiMessage,
    SupportTicket,
    ThothAudience,
    UnlockState,
    WeeklyReckoning,
)


def _iso(value):
    """ISO timestamp or None."""

    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _quest_payload(quest):
    """One quest plus its workout rows."""

    exercises = []
    if quest.is_workout:
        for item in quest.workout_exercises.select_related("exercise").order_by(
            "order", "id"
        ):
            exercises.append(
                {
                    "exercise": item.exercise.name,
                    "order": item.order,
                    "sets": item.sets,
                    "reps": item.reps,
                    "seconds": item.seconds,
                    "is_done": item.is_done,
                    "pain_flagged": item.pain_flagged,
                }
            )
    return {
        "id": quest.id,
        "title": quest.title,
        "goal_id": quest.goal_id,
        "scheduled_date": _iso(quest.scheduled_date),
        "order": quest.order,
        "is_enabled": quest.is_enabled,
        "category": quest.category,
        "is_daily_report": quest.is_daily_report,
        "start_time": _iso(quest.start_time),
        "anchor_time": _iso(quest.anchor_time),
        "duration_minutes": quest.duration_minutes,
        "is_completed": quest.is_completed,
        "is_failed": quest.is_failed,
        "completed_at": _iso(quest.completed_at),
        "notes": quest.notes,
        "is_workout": quest.is_workout,
        "one_more_declined": quest.one_more_declined,
        "exercises": exercises,
    }


def build_user_export(user):
    """Return a JSON-serialisable snapshot of this hunter's data."""

    profile = getattr(user, "profile", None)
    profile_data = None
    if profile is not None:
        profile_data = {
            "display_name": profile.display_name,
            "points": profile.points,
            "xp": profile.xp,
            "level": profile.level,
            "rank": profile.rank,
            "rest_days": profile.rest_days,
            "terms_consent_at": _iso(profile.terms_consent_at),
            "terms_consent_version": profile.terms_consent_version,
        }

    quests = [
        _quest_payload(quest)
        for quest in Quest.objects.filter(user=user).order_by(
            "scheduled_date", "order", "id"
        )
    ]
    workouts = [quest for quest in quests if quest["is_workout"]]
    goals = [
        {
            "id": goal.id,
            "title": goal.title,
            "why_it_matters": goal.why_it_matters,
            "success_definition": goal.success_definition,
            "term": goal.term,
            "end_date": _iso(goal.end_date),
            "created_at": _iso(goal.created_at),
            "is_active": goal.is_active,
            "is_completed": goal.is_completed,
            "is_major": goal.is_major,
        }
        for goal in Goal.objects.filter(user=user).order_by("id")
    ]
    reports = [
        {
            "id": report.id,
            "goal_id": report.goal_id,
            "text": report.text,
            "proof_url": report.proof_url,
            "proof_image": report.proof_image.name if report.proof_image else "",
            "honesty_admitted": report.honesty_admitted,
            "flags": report.flags,
            "verdict": report.verdict,
            "reason": report.reason,
            "missing": report.missing,
            "proof_bonus_xp": report.proof_bonus_xp,
            "created_at": _iso(report.created_at),
        }
        for report in GoalCompletionReport.objects.filter(user=user).order_by("id")
    ]
    messages = [
        {
            "id": message.id,
            "role": message.role,
            "content": message.content,
            "created_at": _iso(message.created_at),
        }
        for message in SenseiMessage.objects.filter(user=user).order_by(
            "created_at", "id"
        )
    ]
    days = [
        {
            "date": _iso(day.date),
            "start_time": _iso(day.start_time),
            "day_started": day.day_started,
            "is_cleared": day.is_cleared,
            "notes": day.notes,
        }
        for day in DaySchedule.objects.filter(user=user).order_by("date")
    ]

    return {
        "exported_at": timezone.now().isoformat(),
        "account": {
            "username": user.username,
            "email": user.email,
            "date_joined": _iso(user.date_joined),
            "last_login": _iso(user.last_login),
        },
        "profile": profile_data,
        "quests": quests,
        "workouts": workouts,
        "goals": goals,
        "reports": reports,
        "sensei_messages": messages,
        "day_schedules": days,
        "judgments": [
            {
                "id": row.id,
                "quest_id": row.quest_id,
                "goal_id": row.goal_id,
                "reflection_text": row.reflection_text,
                "verdict": row.verdict,
                "reason": row.reason,
                "created_at": _iso(row.created_at),
            }
            for row in GoalJudgment.objects.filter(user=user).order_by("id")
        ],
        "unlock_state": _optional_one_to_one(user, "unlock_state"),
        "onboarding": _onboarding_payload(user),
        "support_tickets": [
            {
                "id": ticket.id,
                "topic": ticket.topic,
                "message": ticket.message,
                "status": ticket.status,
                "created_at": _iso(ticket.created_at),
            }
            for ticket in SupportTicket.objects.filter(user=user).order_by("id")
        ],
    }


def _optional_one_to_one(user, attr):
    """Dump a one-to-one row as a dict of field values, or None."""

    try:
        row = getattr(user, attr)
    except Exception:
        return None
    if row is None:
        return None
    data = {}
    for field in row._meta.fields:
        if field.name in {"id", "user"}:
            continue
        data[field.name] = _iso(getattr(row, field.name))
    return data


def _onboarding_payload(user):
    """Onboarding answers, or None."""

    try:
        row = user.onboarding_profile
    except OnboardingProfile.DoesNotExist:
        return None
    except Exception:
        return None
    return {
        "main_goal": row.main_goal,
        "training_level": row.training_level,
        "free_days_times": row.free_days_times,
        "rest_days_text": row.rest_days_text,
        "quit_reason": row.quit_reason,
        "status": row.status,
        "proposed_plan": row.proposed_plan,
        "plan_summary": row.plan_summary,
    }


def delete_user_account(user):
    """Remove this hunter, owned rows, and private proof files.

    GoalCompletionReport.proof_image lives on disk. Django deletes
    the database row on CASCADE but does not always remove the file,
    so proofs are unlinked first. Support tickets use SET_NULL, so
    they are deleted here rather than left as anonymous leftovers.
    """

    user_id = user.pk
    reports = list(GoalCompletionReport.objects.filter(user_id=user_id))
    for report in reports:
        if report.proof_image:
            report.proof_image.delete(save=False)

    SupportTicket.objects.filter(user_id=user_id).delete()
    SenseiMessage.objects.filter(user_id=user_id).delete()
    GoalJudgment.objects.filter(user_id=user_id).delete()
    RestrictionState.objects.filter(user_id=user_id).delete()
    MindTrainingCompletion.objects.filter(user_id=user_id).delete()
    ThothAudience.objects.filter(user_id=user_id).delete()
    MorningBriefing.objects.filter(user_id=user_id).delete()
    WeeklyReckoning.objects.filter(user_id=user_id).delete()
    OneMoreSet.objects.filter(user_id=user_id).delete()
    HardThingFirstAward.objects.filter(user_id=user_id).delete()
    UnlockState.objects.filter(user_id=user_id).delete()
    OnboardingProfile.objects.filter(user_id=user_id).delete()
    GoalCompletionReport.objects.filter(user_id=user_id).delete()
    Quest.objects.filter(user_id=user_id).delete()
    Goal.objects.filter(user_id=user_id).delete()
    DaySchedule.objects.filter(user_id=user_id).delete()

    User.objects.filter(pk=user_id).delete()
    return user_id
