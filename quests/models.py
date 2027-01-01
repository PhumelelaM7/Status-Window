from django.db import models
from goals.models import Goal
from datetime import time
from django.contrib.auth.models import User
from django.contrib.staticfiles.finders import find
from django.utils.text import slugify


class Exercise(models.Model):
    """One movement in the shared workout library.

    Exercises are global, not per-user. A workout quest links to
    these rows through QuestExercise so each session can set its
    own sets, reps or seconds, and done flag.
    """

    PUSH = "push"
    PULL = "pull"
    LEGS = "legs"
    CORE = "core"
    MOBILITY = "mobility"
    CARDIO = "cardio"
    CATEGORY_CHOICES = [
        (PUSH, "Push"),
        (PULL, "Pull"),
        (LEGS, "Legs"),
        (CORE, "Core"),
        (MOBILITY, "Mobility"),
        (CARDIO, "Cardio"),
    ]
    CATEGORY_GLYPHS = {
        PUSH: "▲",
        PULL: "▼",
        LEGS: "◆",
        CORE: "■",
        MOBILITY: "○",
        CARDIO: "●",
    }

    name = models.CharField(max_length=80)
    slug = models.SlugField(max_length=80, unique=True)
    category = models.CharField(max_length=12, choices=CATEGORY_CHOICES)
    # Short comma-separated list, shown as live text on the card.
    primary_muscles = models.CharField(max_length=120)
    default_sets = models.PositiveIntegerField(default=3)
    default_reps = models.PositiveIntegerField(blank=True, null=True)
    default_seconds = models.PositiveIntegerField(blank=True, null=True)
    rest_seconds = models.PositiveIntegerField(default=60)
    # Two or three cues, one per line.
    form_tips = models.TextField()
    # Optional static path, for example img/exercises/push-up.jpg.
    image_path = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        """Fill a blank slug from the exercise name."""

        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    @property
    def category_glyph(self):
        """System-window glyph for this exercise's category."""

        return self.CATEGORY_GLYPHS.get(self.category, "◇")

    @property
    def form_tip_list(self):
        """Form tips as a list of non-empty lines."""

        return [line.strip() for line in (self.form_tips or "").splitlines() if line.strip()]

    @property
    def has_image(self):
        """True when image_path is set and the static file is present."""

        if not self.image_path:
            return False
        return bool(find(self.image_path))

    def dose_label(self, sets=None, reps=None, seconds=None):
        """Phone-friendly sets × reps or sets × seconds label."""

        sets = self.default_sets if sets is None else sets
        reps = self.default_reps if reps is None else reps
        seconds = self.default_seconds if seconds is None else seconds
        if seconds:
            return f"{sets} × {seconds}s"
        if reps:
            return f"{sets} × {reps}"
        return f"{sets} sets"


class Quest(models.Model):
    """A single scheduled task on a given day.

    Quests can exist on their own (a plain daily schedule item) or
    be linked to a Goal, in which case completing quests is how a
    goal actually gets worked on day to day.

    start_time is no longer typed in directly for most quests — it
    gets computed from order + duration, the same way the original
    Kivy version's compute_schedule() worked. It stays on the model
    so we can still store/display the result, but the view will
    recalculate and overwrite it based on order.
    """

    # Which user this quest belongs to. Every quest must have an
    # owner, same reasoning as Goal.
    user = models.ForeignKey(User, on_delete=models.CASCADE)

    # Short label for the quest, e.g. "Read Python docs, chapter 3"
    title = models.CharField(max_length=200)

    # Optional link back to a Goal. blank=True lets the admin form
    # leave it empty; null=True lets the database store "no goal".
    # on_delete=SET_NULL means if a Goal is deleted, linked quests
    # survive as plain, goal-less quests rather than being deleted.
    goal = models.ForeignKey(
        Goal,
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
        related_name="quests",
    )

    # The calendar date this quest is scheduled for
    scheduled_date = models.DateField()

    # Position within the day's schedule, lowest first. This is
    # what lets quests be reordered, the way the original app's
    # up/down arrows worked.
    order = models.PositiveIntegerField(default=0)

    # Whether this quest currently counts toward today's schedule.
    # A disabled quest is skipped when computing start/end times,
    # but stays in the database rather than being deleted.
    is_enabled = models.BooleanField(default=True)

    # Water ring: catogirizes how firm this quest's commitment is.
    # Essential = must happen. Flexible = can move if needed.
    # Optional = would be good, but isnt essential. Each category
    # gets its own independent mini-schedule on the daily view,
    # rather than competing for the same time slots.
    ESSENTIAL = "essential"
    FLEXIBLE = "flexible"
    OPTIONAL = "optional"
    CATEGORY_CHOICES = [
        (ESSENTIAL, "Essential"),
        (FLEXIBLE, "Flexible"),
        (OPTIONAL, "Optional"),
    ]

    category = models.CharField(
        max_length=10,
        choices=CATEGORY_CHOICES,
        default=ESSENTIAL,
    )

    # The Report button completes these quests in one tap. A flag
    # rather than a title match, because titles are free text and
    # a typo or rename would silently skip a quest.
    is_daily_report = models.BooleanField(
        default=False,
        verbose_name="Include in daily report",
        help_text=(
            "Tick this for the quests the Report button should "
            "complete. Matching a flag instead of the title means "
            "a rename still counts."
        ),
    )

    # Computed/stored start time
    start_time = models.TimeField(default=time(9, 30))

    # When set, this quest's start time is "pinned" to this exact
    # clock time rather than following the normal cascade from the
    # previous quest.
    anchor_time = models.TimeField(blank=True, null=True)

    # How long the quest is expected to take, in minutes
    duration_minutes = models.PositiveIntegerField(default=30)

    # Whether the quest has been completed
    is_completed = models.BooleanField(default=False)

    # Whether this quest's time passed while still incomplete and
    # the user chose not to reschedule it
    is_failed = models.BooleanField(default=False)

    # Timestamp for when it was actually marked complete (if it was)
    completed_at = models.DateTimeField(blank=True, null=True)

    # Free-text notes the user can attach to this quest
    notes = models.TextField(blank=True)

    # Workout quests are the daily training anchor. They always
    # count as Essential and complete only after every linked
    # exercise is ticked.
    is_workout = models.BooleanField(
        default=False,
        verbose_name="Workout quest",
        help_text=(
            "Tick this to make the quest a workout. Workout quests "
            "always count as Essential and need every exercise done."
        ),
    )

    # Stops a missed workout from opening the Penalty Zone twice.
    workout_penalty_applied = models.BooleanField(default=False)

    # Optional One More offer. Declining stores this so the card
    # stays closed. Declining never awards or removes XP.
    one_more_declined = models.BooleanField(default=False)

    exercises = models.ManyToManyField(
        Exercise,
        through="QuestExercise",
        related_name="quests",
        blank=True,
    )

    class Meta:
        # Default ordering whenever we query Quest without
        # specifying our own .order_by()
        ordering = ["scheduled_date", "order"]

    def __str__(self):
        return f"{self.title} ({self.scheduled_date})"

    def save(self, *args, **kwargs):
        """Workout quests always sit in the Essential tier."""

        if self.is_workout:
            self.category = self.ESSENTIAL
        super().save(*args, **kwargs)

    def workout_items(self):
        """Ordered exercise rows for this workout quest."""

        return self.workout_exercises.select_related("exercise").order_by(
            "order", "id"
        )

    def workout_ready_to_complete(self):
        """True when this is not a workout, or every exercise is done."""

        if not self.is_workout:
            return True
        items = self.workout_exercises.all()
        if not items.exists():
            return False
        # Pain-flagged rows may be skipped. They never block completion.
        return not items.filter(is_done=False, pain_flagged=False).exists()


class QuestExercise(models.Model):
    """One exercise on a workout quest, with its own dose and done flag."""

    quest = models.ForeignKey(
        Quest,
        on_delete=models.CASCADE,
        related_name="workout_exercises",
    )
    exercise = models.ForeignKey(
        Exercise,
        on_delete=models.CASCADE,
        related_name="quest_links",
    )
    order = models.PositiveIntegerField(default=0)
    sets = models.PositiveIntegerField(default=3)
    reps = models.PositiveIntegerField(blank=True, null=True)
    seconds = models.PositiveIntegerField(blank=True, null=True)
    is_done = models.BooleanField(default=False)
    # Hunter-ticked pain, numbness, or tingling. Skip the movement.
    # A pain flag never opens the Penalty Zone.
    pain_flagged = models.BooleanField(default=False)

    class Meta:
        ordering = ["order", "id"]
        unique_together = ("quest", "exercise")

    def __str__(self):
        return f"{self.quest.title}: {self.exercise.name}"

    def dose_label(self):
        """Sets × reps or sets × seconds for this quest row."""

        return self.exercise.dose_label(
            sets=self.sets,
            reps=self.reps,
            seconds=self.seconds,
        )


class OneMoreSet(models.Model):
    """Optional extra set after a workout's listed exercises are done.

    Accepting adds one set to a chosen strength exercise. Marking
    that extra set done awards +10 XP once per workout quest.
    """

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="one_more_sets",
    )
    quest = models.OneToOneField(
        Quest,
        on_delete=models.CASCADE,
        related_name="one_more_set",
    )
    quest_exercise = models.ForeignKey(
        QuestExercise,
        on_delete=models.CASCADE,
        related_name="one_more_sets",
    )
    is_done = models.BooleanField(default=False)
    xp_awarded = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.quest.title} One More ({self.quest_exercise.exercise.name})"


class HardThingFirstAward(models.Model):
    """Once-per-day +5 XP for finishing a workout before noon local time."""

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="hard_thing_first_awards",
    )
    date = models.DateField()
    quest = models.ForeignKey(
        Quest,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="hard_thing_first_awards",
    )
    xp_awarded = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "date"],
                name="unique_hard_thing_first_per_day",
            ),
        ]

    def __str__(self):
        return f"{self.user} Hard thing first {self.date}"


class DaySchedule(models.Model):
    """Per-day settings: what time the schedule starts, whether the
    day has been marked cleared (streak tracking), whether the day
    has been started, and general notes for the day.

    One row per user per calendar date.
    """

    # Which user this day's schedule belongs to — each user has
    # their own independent DaySchedule per calendar date
    user = models.ForeignKey(User, on_delete=models.CASCADE)

    # The calendar date this schedule is for
    date = models.DateField()

    # What time the schedule starts for this day
    start_time = models.TimeField(default=time(9, 30))

    # Whether the user has committed to starting this day by
    # pressing "Start My Day"
    day_started = models.BooleanField(default=False)

    # Whether this day has been marked "cleared"
    is_cleared = models.BooleanField(default=False)

    # Free-text notes for the day as a whole
    notes = models.TextField(blank=True)

    class Meta:
        # A user can only have one DaySchedule per date, but
        # different users can each have their own for the same date
        unique_together = ("user", "date")

    def __str__(self):
        return f"{self.date} (starts {self.start_time})"
