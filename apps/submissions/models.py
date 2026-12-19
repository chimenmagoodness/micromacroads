import uuid
from django.conf import settings
from django.db import models


class Submission(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SUBMITTED = "submitted", "Submitted"
        UNDER_REVIEW = "under_review", "Under review"
        REVISION_REQUESTED = "revision_requested", "Revision requested"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        ESCALATED = "escalated", "Escalated"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    participant = models.ForeignKey("reservations.Participant", on_delete=models.CASCADE, related_name="submissions")
    deliverable = models.ForeignKey("deliverables.Deliverable", on_delete=models.CASCADE, related_name="submissions")
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.CASCADE, related_name="submissions")
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, related_name="submissions")
    url = models.URLField(blank=True)
    file_reference = models.CharField(max_length=500, blank=True, help_text="Safe storage reference / uploaded file path (validated, never executed)")
    uploaded_file = models.FileField(upload_to="submissions/%Y/%m/", null=True, blank=True)
    platform = models.CharField(max_length=40, blank=True)
    caption = models.TextField(blank=True)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.SUBMITTED, db_index=True)
    submitted_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_history = models.JSONField(default=list, blank=True)
    feedback = models.TextField(blank=True)
    rejection_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("campaign", "status")), models.Index(fields=("creator", "status")), models.Index(fields=("deliverable", "status"))]

    def __str__(self):
        return f"Submission {self.id} ({self.status})"


class SubmissionReview(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name="reviews")
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    decision = models.CharField(max_length=24)
    reason = models.TextField(blank=True)
    feedback = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class MetricSnapshot(models.Model):
    class Source(models.TextChoices):
        MANUAL = "manual", "Manually entered"
        PUBLIC_OBSERVED = "public_observed", "Publicly observed"
        API = "api", "API verified"

    class Verification(models.TextChoices):
        UNVERIFIED = "unverified", "Unverified"
        MANUAL = "manual_unverified", "Manual / unverified"
        PENDING = "pending", "Pending verification"
        VERIFIED = "verified", "Verified"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    participant = models.ForeignKey("reservations.Participant", on_delete=models.CASCADE, related_name="metric_snapshots", null=True, blank=True)
    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name="metric_snapshots", null=True, blank=True)
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.CASCADE, related_name="metric_snapshots")
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, related_name="metric_snapshots")
    platform = models.CharField(max_length=40, blank=True)
    external_content_reference = models.URLField(blank=True)
    views = models.PositiveBigIntegerField(default=0)
    likes = models.PositiveBigIntegerField(default=0)
    comments = models.PositiveBigIntegerField(default=0)
    shares = models.PositiveBigIntegerField(default=0)
    extra_metrics = models.JSONField(default=dict, blank=True)
    source = models.CharField(max_length=20, choices=Source.choices, default=Source.MANUAL)
    verification_status = models.CharField(max_length=24, choices=Verification.choices, default=Verification.MANUAL)
    collection_method = models.CharField(max_length=60, default="manual_entry")
    unavailable_reason = models.TextField(blank=True)
    observed_at = models.DateTimeField()
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="metric_snapshots_recorded")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-observed_at"]
        indexes = [models.Index(fields=("participant", "observed_at")), models.Index(fields=("campaign", "observed_at"))]

    def __str__(self):
        return f"Snapshot {self.id} views={self.views} likes={self.likes}"
