import uuid
from django.conf import settings
from django.db import models

class CreatorProfile(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="creator_profile")
    display_name = models.CharField(max_length=120)
    niche = models.CharField(max_length=80, blank=True)
    bio = models.TextField(blank=True)
    country = models.CharField(max_length=80, blank=True)
    city = models.CharField(max_length=100, blank=True)
    profile_image = models.URLField(blank=True)
    categories = models.JSONField(default=list, blank=True)
    languages = models.JSONField(default=list, blank=True)
    platforms = models.JSONField(default=list, blank=True)
    content_preferences = models.JSONField(default=dict, blank=True)
    portfolio_links = models.JSONField(default=list, blank=True)
    media_kit = models.JSONField(default=dict, blank=True)
    contact_preferences = models.JSONField(default=dict, blank=True)
    is_public = models.BooleanField(default=False, db_index=True)
    profile_complete = models.PositiveSmallIntegerField(default=25)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    def __str__(self): return self.display_name


class CreatorAchievement(models.Model):
    """Configurable achievement definition. Awarded only from verified platform events."""

    class Category(models.TextChoices):
        CAMPAIGN = "campaign", "Campaign"
        REPUTATION = "reputation", "Reputation"
        LICENSING = "licensing", "Licensing"
        VERIFICATION = "verification", "Verification"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=200)
    description = models.TextField()
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.CAMPAIGN)
    criteria = models.JSONField(default=dict, help_text="E.g. {\"type\":\"campaign_completion\",\"count\":5}")
    is_active = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey("accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="achievements_created")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["title"]
        constraints = [models.UniqueConstraint(fields=("title",), name="unique_achievement_title")]

    def __str__(self):
        return self.title


class CreatorAchievementAward(models.Model):
    """Award of a CreatorAchievement to a creator (deduplicated per achievement+creator)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    achievement = models.ForeignKey(CreatorAchievement, on_delete=models.CASCADE, related_name="awards")
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, related_name="achievement_awards")
    awarded_at = models.DateTimeField(auto_now_add=True)
    evidence = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("achievement", "creator"), name="unique_achievement_award_per_creator")]
        indexes = [models.Index(fields=("creator", "awarded_at"))]

    def __str__(self):
        return f"{self.creator} · {self.achievement}"
