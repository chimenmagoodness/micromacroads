import uuid
from django.db import models


class PerformanceSnapshot(models.Model):
    """Daily aggregate of latest metric snapshots. creator=null means campaign-level row."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.CASCADE, related_name="performance_snapshots")
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, null=True, blank=True, related_name="performance_snapshots")
    snapshot_date = models.DateField(db_index=True)
    views = models.PositiveBigIntegerField(default=0)
    likes = models.PositiveBigIntegerField(default=0)
    comments = models.PositiveBigIntegerField(default=0)
    shares = models.PositiveBigIntegerField(default=0)
    participants_count = models.PositiveIntegerField(default=0)
    qualified_count = models.PositiveIntegerField(default=0)
    submissions_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-snapshot_date"]
        indexes = [models.Index(fields=("campaign", "snapshot_date")), models.Index(fields=("creator", "snapshot_date"))]

    def __str__(self):
        return f"Perf {self.campaign_id} {self.snapshot_date}"


class AnalyticsCache(models.Model):
    """Cached non-sensitive analytics summary for dashboards.

    Never caches financial balances, permissions, reservation capacity or payment state.
    """

    class Subject(models.TextChoices):
        CREATOR = "creator", "Creator"
        BRAND = "brand", "Brand"
        CAMPAIGN = "campaign", "Campaign"
        PLATFORM = "platform", "Platform"

    class Kind(models.TextChoices):
        OVERVIEW = "overview", "Overview"
        TREND = "trend", "Trend"
        INSIGHTS = "insights", "Insights"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    subject = models.CharField(max_length=20, choices=Subject.choices, db_index=True)
    subject_id = models.UUIDField(db_index=True, help_text="creator/brand/campaign/platform id (platform uses all-zeros)")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    date_from = models.DateField(null=True, blank=True)
    date_to = models.DateField(null=True, blank=True)
    payload = models.JSONField(default=dict)
    computed_at = models.DateTimeField(auto_now=True)
    refresh_after = models.PositiveIntegerField(default=3600, help_text="Seconds until this cache is stale")

    class Meta:
        ordering = ["-computed_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["subject", "subject_id", "kind", "date_from", "date_to"],
                name="unique_analytics_cache_key",
            )
        ]
        indexes = [models.Index(fields=("subject", "kind", "computed_at"))]

    def is_stale(self) -> bool:
        from django.utils import timezone
        return (timezone.now() - self.computed_at).total_seconds() >= self.refresh_after

    def __str__(self):
        return f"Cache {self.subject} {self.kind} {self.subject_id}"


class ReportRequest(models.Model):
    """Requested export/report generation (CSV/PDF). Processed by Celery."""

    class Format(models.TextChoices):
        CSV = "csv", "CSV"
        PDF = "pdf", "PDF"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        COMPLETE = "complete", "Complete"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    requester = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="report_requests")
    brand = models.ForeignKey("brands.BrandProfile", on_delete=models.CASCADE, related_name="report_requests", null=True, blank=True)
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, related_name="report_requests", null=True, blank=True)
    kind = models.CharField(max_length=40, db_index=True, help_text="creator_report|brand_report|platform_growth|financial|marketplace|operational")
    format = models.CharField(max_length=10, choices=Format.choices, default=Format.CSV)
    date_from = models.DateField(null=True, blank=True)
    date_to = models.DateField(null=True, blank=True)
    params = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    file_path = models.CharField(max_length=500, blank=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("kind", "status", "created_at"))]

    def __str__(self):
        return f"Report {self.kind} {self.status}"
