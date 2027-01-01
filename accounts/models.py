from django.db import models
from django.contrib.auth.models import User
from django.db.models.signals import post_save
from django.dispatch import receiver


# Solo Leveling rank ladder. Rank is derived from level, never typed in
# by the user or by Mitoshi. Thresholds stay in one place so Status,
# judgments, and tests all agree.
RANK_E = "E"
RANK_D = "D"
RANK_C = "C"
RANK_B = "B"
RANK_A = "A"
RANK_S = "S"
RANK_CHOICES = [
    (RANK_E, "E"),
    (RANK_D, "D"),
    (RANK_C, "C"),
    (RANK_B, "B"),
    (RANK_A, "A"),
    (RANK_S, "S"),
]

# XP needed to leave the current level. Level 1 starts at 0 XP.
XP_PER_LEVEL = 100

# Minimum level required for each rank. Rank E is the default floor.
RANK_LEVEL_FLOORS = (
    (50, RANK_S),
    (30, RANK_A),
    (20, RANK_B),
    (10, RANK_C),
    (5, RANK_D),
    (1, RANK_E),
)


def level_for_xp(xp):
    """Return the level that matches a lifetime XP total.

    Level 1 covers 0–99 XP, level 2 covers 100–199, and so on.
    Negative XP is treated as zero so a bad write cannot drop
    someone below the starting level.
    """

    safe_xp = max(0, int(xp or 0))
    return 1 + (safe_xp // XP_PER_LEVEL)


def rank_for_level(level):
    """Map a level onto the E–S rank ladder."""

    safe_level = max(1, int(level or 1))
    for floor, rank in RANK_LEVEL_FLOORS:
        if safe_level >= floor:
            return rank
    return RANK_E


class Profile(models.Model):
    """
    Extra information attached to a Django User account.

    Linked one-to-one with Django's built-in User model, rather
    than replaing it - this is the standard, safer way to add
    custom fields to user accounts.
    """

    # OneToOneField means each User has exactly one Profile, and
    # each Profile belongs to exactly one User. on_delete=CASCADE
    # means deleting a User also deletes their profile automatically
    user = models.OneToOneField(User, on_delete=models.CASCADE)

    # A friendly display name, seperate from the login username -
    # e.g "Susan" instead of a username like "susan_zps"
    display_name = models.CharField(max_length=100, blank=True)

    # Points earned through the gamified quest/goal system. Starts
    # at 0; the actual awarding logic will be built seperately once
    # this model exists.
    points = models.IntegerField(default=0)

    # Lifetime experience. Level and rank are derived from this
    # total so the Status screen never shows invented numbers.
    xp = models.PositiveIntegerField(default=0)

    # Current hunter level, starting at 1. Recalculated from XP
    # whenever progression is allowed to move.
    level = models.PositiveIntegerField(default=1)

    # Hunter rank on the Solo Leveling E–S ladder. Frozen while a
    # Penalty Zone restriction locks rank_progress.
    rank = models.CharField(
        max_length=1,
        choices=RANK_CHOICES,
        default=RANK_E,
    )

    # Weekday numbers matching date.weekday(): Monday=0 ... Sunday=6.
    # Empty means no weekly rest days.
    rest_days = models.JSONField(default=list, blank=True)

    # Signup consent for Terms, Privacy, and health-related workout data.
    # Existing accounts created before this field stay null until they agree.
    terms_consent_at = models.DateTimeField(blank=True, null=True)
    terms_consent_version = models.CharField(max_length=32, blank=True)

    def rest_weekday_set(self):
        """Return this hunter's rest weekdays as a set of ints."""

        days = set()
        for value in self.rest_days or []:
            try:
                day = int(value)
            except (TypeError, ValueError):
                continue
            if 0 <= day <= 6:
                days.add(day)
        return days

    def is_rest_day(self, day):
        """True when `day` falls on a configured weekly rest day."""

        return day.weekday() in self.rest_weekday_set()

    def adjust_points(self, delta):
        """Add or subtract points, and never let the total go below zero.

        delta is positive when something is completed and negative
        when that completion is undone. update_fields avoids
        rewriting the rest of the row.
        """

        self.points = max(0, self.points + delta)
        self.save(update_fields=["points"])

    def sync_level_and_rank(self):
        """Rewrite level and rank from the current XP total."""

        self.level = level_for_xp(self.xp)
        self.rank = rank_for_level(self.level)

    def award_xp(self, amount, frozen=False):
        """Add (or subtract) XP and refresh level/rank unless frozen.

        frozen=True is how an active Penalty Zone lock on
        rank_progress stops the ladder from moving. XP never
        drops below zero.
        """

        if frozen or not amount:
            return False

        self.xp = max(0, int(self.xp) + int(amount))
        self.sync_level_and_rank()
        self.save(update_fields=["xp", "level", "rank"])
        return True

    def __str__(self):
        # Shown in the admin panel - falls back to the username if
        # no display name has been set yet
        return self.display_name or self.user.username


class RateLimitHit(models.Model):
    """One counted POST against a login or public-form rate limit."""

    bucket = models.CharField(max_length=32)
    ident = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["bucket", "ident", "created_at"]),
        ]
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.bucket} {self.ident} {self.created_at:%Y-%m-%d %H:%M}"


@receiver(post_save, sender=User)
def create_or_update_profile(sender, instance, created, **kwargs):
    """
    Automatically create a Profile whenever a new User is saved.

    post_save fires every time a User is saved, whether newly
    created or just updated. The 'created' flag tells us which - 
    we only want to make a new Profile the first time, not every
    time an existing user's info changes.
    """

    if created:
        Profile.objects.create(user=instance)
