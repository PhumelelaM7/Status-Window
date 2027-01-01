from django.contrib import admin
from .models import Goal, GoalCompletionReport


# Registering Goal makes it visible and editable in /admin
admin.site.register(Goal)
admin.site.register(GoalCompletionReport)