import os
import uuid

from django.db import models
from django.contrib.auth.models import User
from django.urls import reverse

from .storage import private_proof_storage


def goal_proof_upload_to(instance, filename):
    """Store proof under MEDIA with a per-user path and a random name.

    The original filename is discarded so a hunter cannot smuggle a
    path or a misleading extension into storage. The real type is
    already checked from file content before this runs.
    """

    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in {".jpg", ".jpeg", ".png", ".webp"}:
        ext = ".jpg"
    user_id = instance.user_id or getattr(instance.goal, "user_id", "unknown")
    return f"goal_proofs/{user_id}/{uuid.uuid4().hex}{ext}"


class Goal(models.Model):
    """A user-defined goal the app helps track and pursue.

    Rooted in the Earth ring: a goal must state why it matters
    and what success looks like, not just carry a title.
    """

    # Choices for the term field: stored value, human-readable label
    SHORT_TERM = "short"
    LONG_TERM = "long"
    TERM_CHOICES = [
        (SHORT_TERM, "Short-term"),
        (LONG_TERM, "Long-term"),
    ]

    # Which user this goal belongs to. Every goal must have an
    # owner - on_delete=CASCADE means if a user account is deleted,
    # their goals are deleted along with it.
    user = models.ForeignKey(User, on_delete=models.CASCADE)

    # Short label for the goal, e.g. "Learn Python"
    title = models.CharField(max_length=200)

    # Earth ring: why this goal matters to the user
    why_it_matters = models.TextField()

    # Earth ring: what success looks like, in the user's own words
    success_definition = models.TextField()

    # Whether this is a short-term or long-term goal
    term = models.CharField(
        max_length=5,
        choices=TERM_CHOICES,
        default=SHORT_TERM,
    )

    # Optional deadline the user sets for this goal — a target to
    # hit. Used to power a countdown display (tied to the Fire
    # ring's emphasis on urgency and full presence). Left blank if
    # the user doesn't want to set one.
    end_date = models.DateField(blank=True, null=True)

    # Timestamp for when the goal was first created
    created_at = models.DateTimeField(auto_now_add=True)

        # Whether the goal is still being actively pursued
    is_active = models.BooleanField(default=True)

    # Whether this goal has actually been achieved. Distinct from
    # is_active — a goal can be inactive without being completed
    # (e.g. abandoned), so this tracks genuine success specifically.
    is_completed = models.BooleanField(default=False)

    # Major goals need proof (an image and/or a URL) before Mitoshi
    # will even look at the completion report.
    is_major = models.BooleanField(
        default=False,
        verbose_name="Major goal",
        help_text="Major goals require proof when you report completion to Mitoshi.",
    )

    def __str__(self):
        # Shown in the Django admin panel and shell for readability
        return self.title


class GoalCompletionReport(models.Model):
    """One hunter report asking Mitoshi to approve a goal completion.

    Every submission is stored, including partial and fail verdicts.
    Proof files live under MEDIA. Flags are computed by Django, never
    by the LLM. The LLM may propose a verdict; Django applies rewards.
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
        User,
        on_delete=models.CASCADE,
        related_name="goal_completion_reports",
    )
    goal = models.ForeignKey(
        Goal,
        on_delete=models.CASCADE,
        related_name="completion_reports",
    )
    text = models.TextField()
    proof_image = models.FileField(
        upload_to=goal_proof_upload_to,
        storage=private_proof_storage,
        blank=True,
        null=True,
    )
    proof_url = models.URLField(blank=True)
    honesty_admitted = models.BooleanField(default=False)
    flags = models.JSONField(default=dict, blank=True)
    verdict = models.CharField(max_length=8, choices=VERDICT_CHOICES)
    reason = models.TextField(blank=True)
    missing = models.TextField(blank=True)
    used_fallback = models.BooleanField(default=False)
    # XP actually awarded as the Proof bonus on this report. Reversed
    # if the goal is later un-completed.
    proof_bonus_xp = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.user} {self.verdict} report for {self.goal_id}"

    @property
    def proof_present(self):
        """True when this report stored an image, a URL, or both."""

        return bool(self.proof_image) or bool(self.proof_url)

    def proof_domain(self):
        """Hostname of the proof URL, or empty string."""

        from .proof import proof_url_domain

        return proof_url_domain(self.proof_url)

    def proof_image_href(self):
        """Login-required URL that streams this report's proof image."""

        if not self.proof_image:
            return ""
        return reverse("goal_proof_image", args=[self.id])

    def text_snippet(self, limit=140):
        """Short report text for the Proof Archive cards."""

        text = (self.text or "").strip()
        if len(text) <= limit:
            return text
        return text[: limit - 1].rstrip() + "..."