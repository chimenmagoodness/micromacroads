import uuid
from django.conf import settings
from django.db import models


class Dispute(models.Model):
    class Category(models.TextChoices):
        SUBMISSION_REJECTION = "submission_rejection", "Submission rejection"
        CAMPAIGN_PARTICIPATION = "campaign_participation", "Campaign participation"
        LICENSING = "licensing", "Licensing"
        INVOICE = "invoice_payment", "Invoice / payment record"
        OTHER = "other", "Other"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        UNDER_REVIEW = "under_review", "Under review"
        RESOLVED = "resolved", "Resolved"
        REJECTED = "rejected", "Rejected"
        CLOSED = "closed", "Closed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    category = models.CharField(max_length=30, choices=Category.choices, default=Category.OTHER, db_index=True)
    related_type = models.CharField(max_length=100, blank=True)
    related_id = models.CharField(max_length=64, blank=True)
    opened_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="disputes_opened")
    respondent = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="disputes_against")
    description = models.TextField()
    evidence_references = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN, db_index=True)
    assigned_reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="disputes_assigned")
    decision = models.CharField(max_length=40, blank=True)
    decision_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("status", "created_at")), models.Index(fields=("related_type", "related_id"))]

    def __str__(self):
        return f"Dispute {self.id} ({self.status})"
