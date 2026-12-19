import uuid
from django.conf import settings
from django.db import models


class Notification(models.Model):
    class Type(models.TextChoices):
        CAMPAIGN_INVITATION = "campaign_invitation", "Campaign invitation"
        RESERVATION = "reservation", "Reservation"
        SUBMISSION = "submission", "Submission"
        PROPOSAL = "proposal", "Proposal"
        LICENSING = "licensing", "Licensing"
        INVOICE = "invoice", "Invoice"
        MESSAGE = "message", "Message"
        DISPUTE = "dispute", "Dispute"
        SYSTEM = "system", "System"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    notification_type = models.CharField(max_length=30, choices=Type.choices, default=Type.SYSTEM, db_index=True)
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True)
    related_type = models.CharField(max_length=100, blank=True)
    related_id = models.CharField(max_length=64, blank=True)
    is_read = models.BooleanField(default=False, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)
    email_status = models.CharField(max_length=20, default="pending", choices=[("pending", "Pending"), ("sent", "Sent"), ("failed", "Failed"), ("skipped", "Skipped")])
    email_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("recipient", "is_read", "created_at"))]

    def __str__(self):
        return self.title
