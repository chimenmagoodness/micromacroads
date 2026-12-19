import uuid
from django.conf import settings
from django.db import models


class Deliverable(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ASSIGNED = "assigned", "Assigned"
        SUBMITTED = "submitted", "Submitted"
        UNDER_REVIEW = "under_review", "Under review"
        REVISION_REQUESTED = "revision_requested", "Revision requested"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        ESCALATED = "escalated", "Escalated"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    participant = models.ForeignKey("reservations.Participant", on_delete=models.CASCADE, related_name="deliverables")
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.CASCADE, related_name="deliverables")
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, related_name="deliverables")
    title = models.CharField(max_length=200)
    deliverable_type = models.CharField(max_length=40, default="video")
    description = models.TextField(blank=True)
    platform = models.CharField(max_length=40, blank=True)
    due_date = models.DateTimeField(null=True, blank=True)
    instructions = models.TextField(blank=True)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.ASSIGNED, db_index=True)
    revision_count = models.PositiveIntegerField(default=0)
    review_history = models.JSONField(default=list, blank=True)
    approval_reason = models.TextField(blank=True)
    rejection_reason = models.TextField(blank=True)
    attachment_url = models.URLField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=("participant", "status")), models.Index(fields=("campaign", "status"))]

    def __str__(self):
        return self.title
