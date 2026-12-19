import uuid
from django.conf import settings
from django.db import models


class ContentVerification(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        CHECKS_COMPLETED = "checks_completed", "Checks completed"
        MANUAL_REVIEW = "manual_review", "Manual review required"
        ESCALATED = "escalated", "Escalated"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    submission = models.OneToOneField("submissions.Submission", on_delete=models.CASCADE, related_name="verification")
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.CASCADE, related_name="content_verifications")
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, related_name="content_verifications")
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.PENDING, db_index=True)
    checks = models.JSONField(default=list, blank=True, help_text="[{name,result(pass/warn/fail),detail}] local deterministic checks")
    ai_provider = models.CharField(max_length=40, default="local_rules")
    ai_status = models.CharField(max_length=24, default="not_configured", choices=[("not_configured", "Not configured"), ("completed", "Completed"), ("failed", "Failed")])
    ai_findings = models.JSONField(default=dict, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="content_verifications_reviewed")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("status", "created_at")), models.Index(fields=("campaign", "status"))]

    def __str__(self):
        return f"Verification {self.id} ({self.status})"


class SocialVerificationRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    social_account = models.ForeignKey("social_accounts.SocialAccount", on_delete=models.CASCADE, related_name="verification_requests")
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, related_name="social_verification_requests")
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    method = models.CharField(max_length=40, default="manual_profile_review")
    verification_code_hash = models.CharField(max_length=64, blank=True)
    evidence_url = models.URLField(blank=True)
    evidence_note = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    review_reason = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="social_verifications_reviewed")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("status", "created_at")), models.Index(fields=("creator", "status"))]

    def __str__(self):
        return f"Social verification {self.id} ({self.status})"
