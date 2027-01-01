from django.contrib import admin

from .models import (
    AnonymousCounselTurn,
    GoalJudgment,
    MindTrainingCompletion,
    MorningBriefing,
    RestrictionState,
    SenseiMessage,
    ThothAudience,
    UnlockState,
)

admin.site.register(SenseiMessage)
admin.site.register(GoalJudgment)
admin.site.register(RestrictionState)
admin.site.register(UnlockState)
admin.site.register(AnonymousCounselTurn)
admin.site.register(MindTrainingCompletion)
admin.site.register(ThothAudience)
admin.site.register(MorningBriefing)
