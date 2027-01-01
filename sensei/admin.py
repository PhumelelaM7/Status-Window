from django.contrib import admin

from .models import (
    AnonymousCounselTurn,
    GoalJudgment,
    MindTrainingCompletion,
    MorningBriefing,
    OnboardingProfile,
    RestrictionState,
    SenseiMessage,
    SupportTicket,
    ThothAudience,
    UnlockState,
    WaitlistSignup,
    WeeklyReckoning,
    GroqCallLog,
    GroqMinuteBudget,
    GroqPauseState,
)

admin.site.register(SenseiMessage)
admin.site.register(GoalJudgment)
admin.site.register(RestrictionState)
admin.site.register(UnlockState)
admin.site.register(AnonymousCounselTurn)
admin.site.register(MindTrainingCompletion)
admin.site.register(ThothAudience)
admin.site.register(MorningBriefing)
admin.site.register(OnboardingProfile)
admin.site.register(SupportTicket)
admin.site.register(WaitlistSignup)
admin.site.register(WeeklyReckoning)
admin.site.register(GroqCallLog)
admin.site.register(GroqMinuteBudget)
admin.site.register(GroqPauseState)
