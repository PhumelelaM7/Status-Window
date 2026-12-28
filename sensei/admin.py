from django.contrib import admin

from .models import GoalJudgment, RestrictionState, SenseiMessage

admin.site.register(SenseiMessage)
admin.site.register(GoalJudgment)
admin.site.register(RestrictionState)
