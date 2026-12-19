import uuid
from django.conf import settings
from django.db import models


class Reservation(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active / held"
        SUBMITTED = "submitted", "Submitted"
        UNDER_REVIEW = "under_review", "Under review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"
        EXPIRED = "expired", "Expired"
        WITHDRAWN = "withdrawn", "Withdrawn"

    OCCUPYING = (Status.ACTIVE, Status.SUBMITTED, Status.UNDER_REVIEW, Status.APPROVED)
    RELEASED = (Status.REJECTED, Status.CANCELLED, Status.EXPIRED, Status.WITHDRAWN)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.CASCADE, related_name="reservations")
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, related_name="reservations")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    reserved_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    terms_version = models.ForeignKey("campaigns.CampaignVersion", on_delete=models.SET_NULL, null=True, blank=True, related_name="reservations")
    terms_snapshot = models.JSONField(default=dict, blank=True)
    eligibility_snapshot = models.JSONField(default=dict, blank=True)
    release_reason = models.CharField(max_length=240, blank=True)
    idempotency_key = models.CharField(max_length=120, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=("campaign", "status")),
            models.Index(fields=("creator", "status")),
            models.Index(fields=("campaign", "creator", "status")),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=("campaign", "creator"),
                condition=models.Q(status__in=["active", "submitted", "under_review", "approved"]),
                name="unique_occupying_reservation_per_creator_campaign",
            )
        ]

    def __str__(self):
        return f"{self.creator_id} @ {self.campaign_id} ({self.status})"


class Participant(models.Model):
    class Status(models.TextChoices):
        RESERVED = "reserved", "Reserved"
        IN_PROGRESS = "in_progress", "In progress"
        SUBMITTED = "submitted", "Submitted"
        UNDER_REVIEW = "under_review", "Under review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        WITHDRAWN = "withdrawn", "Withdrawn"
        COMPLETED = "completed", "Completed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.CASCADE, related_name="participants")
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, related_name="campaign_participations")
    reservation = models.OneToOneField(Reservation, on_delete=models.CASCADE, related_name="participant")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.RESERVED, db_index=True)
    terms_snapshot = models.JSONField(default=dict, blank=True)
    terms_version = models.ForeignKey("campaigns.CampaignVersion", on_delete=models.SET_NULL, null=True, blank=True, related_name="participants")
    joined_at = models.DateTimeField(auto_now_add=True)
    submission_deadline_snapshot = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("campaign", "creator"), name="unique_participant_per_campaign_creator")]
        indexes = [models.Index(fields=("campaign", "status")), models.Index(fields=("creator", "status"))]

    def __str__(self):
        return f"{self.creator_id} in {self.campaign_id}"


class WaitlistEntry(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.CASCADE, related_name="waitlist")
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, related_name="waitlist_entries")
    position = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, default="waiting", choices=[("waiting", "Waiting"), ("offered", "Offered"), ("joined", "Joined"), ("removed", "Removed")], db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("campaign", "creator"), condition=models.Q(status="waiting"), name="unique_waiting_entry")]
        ordering = ["created_at"]
