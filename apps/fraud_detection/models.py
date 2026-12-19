import uuid
from django.conf import settings
from django.db import models


class FraudAssessment(models.Model):
    class Level(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"
        CRITICAL = "critical", "Critical"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        REVIEWED = "reviewed", "Reviewed"
        ESCALATED = "escalated", "Escalated"
        DISMISSED = "dismissed", "Dismissed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    subject_type = models.CharField(max_length=40, db_index=True)
    subject_id = models.CharField(max_length=64, db_index=True)
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, null=True, blank=True, related_name="fraud_assessments")
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.SET_NULL, null=True, blank=True, related_name="fraud_assessments")
    submission = models.ForeignKey("submissions.Submission", on_delete=models.SET_NULL, null=True, blank=True, related_name="fraud_assessments")
    score = models.PositiveSmallIntegerField(default=0)
    level = models.CharField(max_length=12, choices=Level.choices, default=Level.LOW, db_index=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN, db_index=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="fraud_assessments_reviewed")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-score", "-created_at"]
        indexes = [models.Index(fields=("status", "level")), models.Index(fields=("subject_type", "subject_id"))]

    def __str__(self):
        return f"Fraud {self.level} {self.score} {self.subject_type}:{self.subject_id}"


class FraudSignal(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    assessment = models.ForeignKey(FraudAssessment, on_delete=models.CASCADE, related_name="signals")
    signal_type = models.CharField(max_length=60, db_index=True)
    severity = models.CharField(max_length=16, default="medium", choices=[("low", "Low"), ("medium", "Medium"), ("high", "High"), ("critical", "Critical")])
    detail = models.TextField(blank=True)
    evidence = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
