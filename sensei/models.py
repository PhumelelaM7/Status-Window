"""Database models for Mitoshi Sensei chat, judgments, and Penalty Zone."""

from datetime import timedelta

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from goals.models import Goal
from quests.models import Quest


# How many recent turns Mitoshi sees. Older rows stay until the
# 90-day retention helper deletes them.
SLIDING_WINDOW_SIZE = 12

# Chat history older than this is eligible for deletion.
RETENTION_DAYS = 90


class SenseiMessage(models.Model):
    """One turn in a user's conversation with Mitoshi Sensei."""

    ROLE_USER = "user"
    ROLE_ASSISTANT = "assistant"
    ROLE_SYSTEM = "system"
    ROLE_CHOICES = [
        (ROLE_USER, "User"),
        (ROLE_ASSISTANT, "Assistant"),
        (ROLE_SYSTEM, "System"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="sensei_messages",
    )
    role = models.CharField(max_length=16, choices=ROLE_CHOICES)
    content = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"{self.user} [{self.role}] {self.created_at:%Y-%m-%d %H:%M}"

    @classmethod
    def sliding_window(cls, user, limit=SLIDING_WINDOW_SIZE):
        """Return the newest `limit` messages for this user, oldest first.

        The chat prompt uses this window so Groq never receives an
        unbounded history. The HUD still lists the full retained
        thread separately.
        """

        newest = list(
            cls.objects.filter(user=user).order_by("-created_at", "-id")[:limit]
        )
        newest.reverse()
        return newest

    @classmethod
    def purge_expired(cls, days=RETENTION_DAYS):
        """Delete messages older than the retention window.

        Returns the number of rows removed. Safe to call often;
        a no-op when nothing has aged out.
        """

        cutoff = timezone.now() - timedelta(days=days)
        deleted, _ = cls.objects.filter(created_at__lt=cutoff).delete()
        return deleted


class GoalJudgment(models.Model):
    """Mitoshi's verdict on a quest or goal reflection.

    The LLM may propose a verdict, but this row is written only
    after Django services validate the payload. points_delta is
    the amount the service actually applied, not a raw model guess.
    """

    VERDICT_PASS = "pass"
    VERDICT_PARTIAL = "partial"
    VERDICT_FAIL = "fail"
    VERDICT_CHOICES = [
        (VERDICT_PASS, "Pass"),
        (VERDICT_PARTIAL, "Partial"),
        (VERDICT_FAIL, "Fail"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="goal_judgments",
    )
    quest = models.ForeignKey(
        Quest,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="judgments",
    )
    goal = models.ForeignKey(
        Goal,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="judgments",
    )
    reflection_text = models.TextField()
    verdict = models.CharField(max_length=8, choices=VERDICT_CHOICES)
    confidence = models.FloatField(default=0.0)
    points_delta = models.IntegerField(default=0)
    reason = models.TextField(blank=True)
    appealed = models.BooleanField(default=False)
    override_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        target = self.quest or self.goal or "unlinked"
        return f"{self.user} {self.verdict} ({target})"


class RestrictionState(models.Model):
    """In-app Penalty Zone lock with a mandatory Recovery Quest.

    A restriction is never a dead end: the user can always clear it
    by completing the Recovery Quest, or by waiting until expires_at.
    """

    TIER_MIN = 1
    TIER_MAX = 3

    FEATURE_RANK_PROGRESS = "rank_progress"
    FEATURE_FOCUS_PERKS = "focus_perks"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="restriction_states",
    )
    is_active = models.BooleanField(default=True)
    penalty_tier = models.PositiveSmallIntegerField(
        default=1,
        validators=[
            MinValueValidator(TIER_MIN),
            MaxValueValidator(TIER_MAX),
        ],
    )
    locked_features = models.JSONField(default=list, blank=True)
    reason = models.TextField(blank=True)
    expires_at = models.DateTimeField(blank=True, null=True)
    recovery_quest_title = models.CharField(max_length=200)
    recovery_quest_completed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    cleared_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        state = "active" if self.is_active else "cleared"
        return f"{self.user} Penalty Zone tier {self.penalty_tier} ({state})"

    def locks(self, feature):
        """True when this active restriction currently locks `feature`."""

        if not self.is_active:
            return False
        return feature in (self.locked_features or [])

    def is_expired(self, now=None):
        """True when expires_at is set and that moment has passed."""

        if not self.expires_at:
            return False
        return (now or timezone.now()) >= self.expires_at


class UnlockState(models.Model):
    """Permanent Mitoshi-gated feature unlocks for one hunter.

    `step` is the highest ladder rung Django has confirmed from
    real actions. It never moves backward, even if the hunter
    later deletes quests or goals. `announced_step` records which
    unlock notices have already been shown so each one fires once.
    The LLM never writes this row.
    """

    STEP_MAX = 4

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="unlock_state",
    )
    step = models.PositiveSmallIntegerField(default=0)
    announced_step = models.PositiveSmallIntegerField(default=0)
    grandfathered = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "unlock state"
        verbose_name_plural = "unlock states"

    def __str__(self):
        return f"{self.user} unlock step {self.step}"


class MindTrainingCompletion(models.Model):
    """One Mind Training drill finished by a hunter on a calendar day.

    Unique on user + date so the System awards points and XP once.
    drill_key matches sensei.drills. score is the hunter's self-check.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="mind_training_completions",
    )
    drill_key = models.CharField(max_length=40)
    date = models.DateField()
    score = models.PositiveSmallIntegerField()
    score_max = models.PositiveSmallIntegerField()
    points_awarded = models.IntegerField(default=0)
    xp_awarded = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "date"],
                name="unique_mind_training_per_day",
            ),
        ]

    def __str__(self):
        return f"{self.user} {self.drill_key} {self.date} {self.score}/{self.score_max}"


class ThothAudience(models.Model):
    """One audience with Thoth after a hunter completes a goal.

    Django writes every field. Groq may supply the verdict text,
    but rewards, rank, and Penalty Zone changes stay deterministic.
    One row per goal keeps a second completion toggle from granting
    another audience.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="thoth_audiences",
    )
    goal = models.ForeignKey(
        Goal,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="thoth_audiences",
    )
    goal_title = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)
    verdict = models.TextField()
    title_granted = models.CharField(max_length=80)
    xp_awarded = models.IntegerField(default=0)
    rank_before = models.CharField(max_length=1)
    rank_after = models.CharField(max_length=1)
    penalty_lifted = models.BooleanField(default=False)
    seen = models.BooleanField(default=False)
    persona_version = models.CharField(max_length=32, default="thoth-v1")
    quests_kept = models.PositiveIntegerField(default=0)
    quests_missed = models.PositiveIntegerField(default=0)
    days_taken = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["goal"],
                condition=models.Q(goal__isnull=False),
                name="unique_thoth_audience_per_goal",
            ),
        ]

    def __str__(self):
        return f"{self.user} audience for {self.goal_title}"

    def rank_line(self):
        """Decree copy for rank, using the stored before and after values."""

        if self.rank_before == self.rank_after:
            return f"Rank: {self.rank_before} (holds)"
        return f"Rank: {self.rank_before} to {self.rank_after}"

    def xp_line(self):
        """Decree copy for XP, or the early Penalty Zone lift."""

        if self.penalty_lifted:
            return "Penalty Zone lifted"
        return f"+{self.xp_awarded} XP"

    def verdict_snippet(self, limit=90):
        """Short verdict text for the Hall of Thoth list."""

        text = (self.verdict or "").strip()
        if len(text) <= limit:
            return text
        return text[: limit - 1].rstrip() + "..."


class MorningBriefing(models.Model):
    """One Mitoshi morning briefing per hunter per local calendar day.

    The focus line is generated once and cached here so a reload
    never calls Groq again. briefing_seen records that the System
    window already opened for this user on this date.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="morning_briefings",
    )
    date = models.DateField()
    focus_line = models.TextField(blank=True)
    used_fallback = models.BooleanField(default=False)
    briefing_seen = models.BooleanField(default=False)
    # One Essential pick per hunter per local day. Skip records the
    # offer without changing tiers.
    essential_pick_recorded = models.BooleanField(default=False)
    essential_pick_skipped = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "date"],
                name="unique_morning_briefing_per_day",
            ),
        ]

    def __str__(self):
        seen = "seen" if self.briefing_seen else "pending"
        return f"{self.user} briefing {self.date} ({seen})"


class OnboardingProfile(models.Model):
    """Intake answers and the proposed starter plan for one hunter.

    Django writes every field. The LLM may phrase a summary, but it
    never stores answers, quests, or rest days.
    """

    STATUS_PENDING = "pending"
    STATUS_SKIPPED = "skipped"
    STATUS_PROPOSED = "proposed"
    STATUS_ACCEPTED = "accepted"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_SKIPPED, "Skipped"),
        (STATUS_PROPOSED, "Proposed"),
        (STATUS_ACCEPTED, "Accepted"),
    ]

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="onboarding_profile",
    )
    main_goal = models.CharField(max_length=500, blank=True)
    training_level = models.CharField(max_length=40, blank=True)
    free_days_times = models.CharField(max_length=500, blank=True)
    rest_days_text = models.CharField(max_length=500, blank=True)
    quit_reason = models.CharField(max_length=500, blank=True)
    current_question = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(
        max_length=16,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
    )
    proposed_plan = models.JSONField(blank=True, null=True)
    plan_summary = models.TextField(blank=True)
    quit_line = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user} onboarding {self.status}"


class SupportTicket(models.Model):
    """A front-desk support note from a hunter or a visitor.

    Created only when the person submits the support form. Visible
    in admin. No email is sent.
    """

    STATUS_OPEN = "open"
    STATUS_CLOSED = "closed"
    STATUS_CHOICES = [
        (STATUS_OPEN, "Open"),
        (STATUS_CLOSED, "Closed"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="support_tickets",
    )
    topic = models.CharField(max_length=80)
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(
        max_length=16,
        choices=STATUS_CHOICES,
        default=STATUS_OPEN,
    )

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        who = self.user or "anonymous"
        return f"{who} {self.topic} ({self.status})"


class WaitlistSignup(models.Model):
    """Visitor updates sign-up. Consent is required. No email is sent."""

    first_name = models.CharField(max_length=80)
    email = models.EmailField()
    consent = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.first_name} <{self.email}>"


class WeeklyReckoning(models.Model):
    """One weekly reflection per hunter per ISO week of the opening Sunday.

    The card opens on Sunday local time and stays available through
    the following Saturday. Honest misses still earn the XP.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="weekly_reckonings",
    )
    iso_year = models.PositiveIntegerField()
    iso_week = models.PositiveSmallIntegerField()
    week_start = models.DateField()
    excuses_text = models.TextField()
    avoided_text = models.TextField()
    differently_text = models.TextField()
    mitoshi_reply = models.TextField()
    used_fallback = models.BooleanField(default=False)
    honesty_acknowledged = models.BooleanField(default=False)
    xp_awarded = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-week_start", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "iso_year", "iso_week"],
                name="unique_weekly_reckoning_per_iso_week",
            ),
        ]

    def __str__(self):
        return f"{self.user} reckoning {self.iso_year}-W{self.iso_week:02d}"


class AnonymousCounselTurn(models.Model):
    """One logged-out Mitoshi message, used only for IP daily caps.

    No account is attached. The text itself stays in the visitor's
    session so this table cannot become a public chat archive.
    """

    ip_address = models.GenericIPAddressField()
    session_key = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.ip_address} {self.created_at:%Y-%m-%d %H:%M}"


class GroqCallLog(models.Model):
    """One reserved Groq call, used for the per-user daily cap."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="groq_calls",
        blank=True,
        null=True,
    )
    kind = models.CharField(max_length=32)
    tokens = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["user", "created_at"]),
        ]

    def __str__(self):
        who = self.user or "anonymous"
        return f"{who} {self.kind} {self.created_at:%Y-%m-%d %H:%M}"


class GroqMinuteBudget(models.Model):
    """Estimated Groq tokens reserved in one clock minute."""

    minute = models.DateTimeField(unique=True)
    tokens = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-minute"]

    def __str__(self):
        return f"{self.minute:%Y-%m-%d %H:%M} {self.tokens}"


class GroqPauseState(models.Model):
    """Singleton row that pauses Groq after a 429."""

    paused_until = models.DateTimeField(blank=True, null=True)

    def __str__(self):
        return f"paused until {self.paused_until}"
