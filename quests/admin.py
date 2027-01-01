from django.contrib import admin
from .models import Exercise, Quest, QuestExercise

# Registering Quest makes it visible and editable in /admin
admin.site.register(Quest)
admin.site.register(Exercise)
admin.site.register(QuestExercise)
