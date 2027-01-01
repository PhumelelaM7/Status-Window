from django.contrib import admin
from .models import Exercise, HardThingFirstAward, OneMoreSet, Quest, QuestExercise

# Registering Quest makes it visible and editable in /admin
admin.site.register(Quest)
admin.site.register(Exercise)
admin.site.register(QuestExercise)
admin.site.register(OneMoreSet)
admin.site.register(HardThingFirstAward)
