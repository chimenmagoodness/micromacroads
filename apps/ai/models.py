import uuid
from django.conf import settings
from django.db import models


class AIUsageLog(models.Model):
    """Persistent AI usage record for observability and cost control."""

    class Feature(models.TextChoices):
        CAMPAIGN_BRIEF = "campaign_brief", "Campaign brief generation"
        CREATOR_DISCOVERY = "creator_discovery", "Creator discovery"
        PERFORMANCE_ANALYST = "performance_analyst", "Performance analyst"
        CONTENT_ASSIST = "content_assist", "Content assistance"
        GENERAL = "generic", "Generic"

    class Provider(models.TextChoices):
        MOCK = "mock", "Mock"
        OPENAI = "openai", "OpenAI"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    feature = models.CharField(max_length=40, choices=Feature.choices, default=Feature.GENERAL, db_index=True)
    provider = models.CharField(max_length=40, choices=Provider.choices, default=Provider.MOCK)
    model = models.CharField(max_length=120, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="ai_usage_logs")
    organization = models.ForeignKey("brands.BrandProfile", on_delete=models.SET_NULL, null=True, blank=True, related_name="ai_usage_logs")
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    estimated_cost_usd = models.DecimalField(max_digits=10, decimal_places=6, default=0)
    success = models.BooleanField(default=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("feature", "created_at")), models.Index(fields=("user", "created_at"))]

    def __str__(self):
        return f"AI {self.feature} {self.provider} {self.created_at:%Y-%m-%d}"


class AIUsageLimit(models.Model):
    """Configurable AI usage limits per organization or platform-wide."""

    class Scope(models.TextChoices):
        ORGANIZATION = "organization", "Organization"
        PLATFORM = "platform", "Platform-wide"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    scope = models.CharField(max_length=20, choices=Scope.choices, default=Scope.PLATFORM)
    organization = models.ForeignKey("brands.BrandProfile", on_delete=models.CASCADE, null=True, blank=True, related_name="ai_usage_limits")
    feature = models.CharField(max_length=40, blank=True, default="", help_text="Empty = all features")
    daily_calls_limit = models.PositiveIntegerField(default=100)
    monthly_cost_limit_usd = models.DecimalField(max_digits=10, decimal_places=2, default=0, help_text="0 = unlimited")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=("scope", "organization", "feature"))]

    def __str__(self):
        return f"AI limit {self.scope} {self.organization or 'platform'} {self.feature or 'all'}"
