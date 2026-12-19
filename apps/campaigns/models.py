import uuid
from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils.text import slugify


class Campaign(models.Model):
    class Type(models.TextChoices):
        PERFORMANCE = "performance", "Performance"
        AFFILIATE = "affiliate", "Affiliate"
        AMBASSADORSHIP = "ambassadorship", "Ambassadorship"
        CONTENT_PRODUCTION = "content_production", "Content production"
        OTHER = "other", "Other"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PENDING_REVIEW = "pending_review", "Pending review"
        PUBLISHED = "published", "Published"
        PAUSED = "paused", "Paused"
        FULL = "full", "Full"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"
        ARCHIVED = "archived", "Archived"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    brand = models.ForeignKey("brands.BrandProfile", on_delete=models.CASCADE, related_name="campaigns")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="campaigns_created")
    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True, blank=True)
    public_reference = models.CharField(max_length=40, unique=True, blank=True, editable=False)
    description = models.TextField(blank=True)
    objective = models.TextField(blank=True)
    campaign_type = models.CharField(max_length=24, choices=Type.choices, default=Type.PERFORMANCE)
    target_audience = models.TextField(blank=True)
    platforms = models.JSONField(default=list, blank=True)
    creator_categories = models.JSONField(default=list, blank=True)
    brief = models.TextField(blank=True)
    content_guidelines = models.TextField(blank=True)
    required_deliverables = models.JSONField(default=list, blank=True, help_text="List of {title,type,platform,due_date?} dicts")
    prohibited_content = models.TextField(blank=True)
    brand_safety_rules = models.TextField(blank=True)
    total_budget = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"), validators=[MinValueValidator(Decimal("0"))])
    currency = models.CharField(max_length=3, default="NGN")
    max_capacity = models.PositiveIntegerField(validators=[MinValueValidator(1)], default=10)
    reward_per_creator = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"), validators=[MinValueValidator(Decimal("0"))])
    reward_structure = models.JSONField(default=dict, blank=True)
    minimum_views = models.PositiveBigIntegerField(default=0)
    minimum_likes = models.PositiveBigIntegerField(default=0)
    minimum_comments = models.PositiveBigIntegerField(default=0)
    minimum_shares = models.PositiveBigIntegerField(default=0)
    additional_requirements = models.JSONField(default=dict, blank=True)
    application_opens = models.DateTimeField(null=True, blank=True)
    application_closes = models.DateTimeField(null=True, blank=True)
    submission_deadline = models.DateTimeField(null=True, blank=True)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    review_policy = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT, db_index=True)
    terms_version_label = models.CharField(max_length=20, default="v1")
    current_version = models.ForeignKey("campaigns.CampaignVersion", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    reservation_hold_hours = models.PositiveIntegerField(default=48)
    licensing_terms = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("brand", "status")), models.Index(fields=("status", "application_closes"))]

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.title)[:180] or str(self.id)[:8]
            candidate, i = base, 2
            while Campaign.objects.exclude(pk=self.pk).filter(slug=candidate).exists():
                candidate, i = f"{base}-{i}", i + 1
            self.slug = candidate
        if not self.public_reference:
            self.public_reference = f"CMP-{str(self.id).replace('-', '')[:10].upper()}"
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title


class CampaignVersion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    campaign = models.ForeignKey(Campaign, on_delete=models.CASCADE, related_name="versions")
    version_no = models.PositiveIntegerField()
    terms_version_label = models.CharField(max_length=20)
    snapshot = models.JSONField(default=dict)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["version_no"]
        constraints = [models.UniqueConstraint(fields=("campaign", "version_no"), name="unique_campaign_version_no")]

    def __str__(self):
        return f"{self.campaign_id} {self.terms_version_label}"


class CampaignTemplate(models.Model):
    """Reusable campaign configuration for brands. Templates do not duplicate
    financial transactions, participant records or payment references."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    brand = models.ForeignKey("brands.BrandProfile", on_delete=models.CASCADE, related_name="campaign_templates")
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=24, blank=True)
    config = models.JSONField(default=dict, help_text="Campaign-compatible fields: campaign_type, platforms, creator_categories, required_deliverables, minimum_views/likes/comments/shares, reward_per_creator, max_capacity, content_guidelines, prohibited_content, etc.")
    is_active = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey("accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="campaign_templates_created")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=("brand", "name"), name="unique_campaign_template_name")]
        indexes = [models.Index(fields=("brand", "is_active"))]

    def __str__(self):
        return f"{self.brand} · {self.name}"


class RecurringCampaignSchedule(models.Model):
    """Recurring campaign generation schedule (Celery Beat). Never auto-publishes unfunded campaigns."""

    class Frequency(models.TextChoices):
        DAILY = "daily", "Daily"
        WEEKLY = "weekly", "Weekly"
        MONTHLY = "monthly", "Monthly"
        YEARLY = "yearly", "Yearly"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    brand = models.ForeignKey("brands.BrandProfile", on_delete=models.CASCADE, related_name="recurring_campaigns")
    template = models.ForeignKey(CampaignTemplate, on_delete=models.CASCADE, related_name="recurring_schedules", null=True, blank=True)
    name = models.CharField(max_length=200)
    frequency = models.CharField(max_length=12, choices=Frequency.choices, default=Frequency.WEEKLY)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True, help_text="None = indefinitely")
    max_occurrences = models.PositiveIntegerField(default=0, help_text="0 = unlimited")
    campaign_config = models.JSONField(default=dict, help_text="Overrides for generated campaign from template/config")
    is_active = models.BooleanField(default=True, db_index=True)
    next_run_at = models.DateTimeField(db_index=True)
    last_occurrence_index = models.PositiveIntegerField(default=0)
    last_run_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["next_run_at"]
        indexes = [models.Index(fields=("brand", "is_active")), models.Index(fields=("is_active", "next_run_at"))]

    def __str__(self):
        return f"Recurring {self.name} ({self.frequency})"
