import uuid
from django.conf import settings
from django.db import models


class WorkflowRule(models.Model):
    """Configurable workflow automation rule.

    Triggers are time/state based. Conditions are evaluated against current
    persisted records; actions delegate to the existing domain services so all
    business rules (capacity, permissions, idempotency) still apply.
    """

    class Trigger(models.TextChoices):
        CAMPAIGN_SUBMISSION_DEADLINE_PASSED = "campaign_submission_deadline_passed", "Campaign submission deadline passed"
        CAMPAIGN_END_PASSED = "campaign_end_passed", "Campaign end date passed"
        CAMPAIGN_CAPACITY_FULL = "campaign_capacity_full", "Campaign capacity full"
        SUBMISSION_STALE_UNREVIEWED = "submission_stale_unreviewed", "Submission stale and unreviewed"
        RESERVATION_EXPIRED = "reservation_expired", "Reservation hold expired"

    class AppliesTo(models.TextChoices):
        CAMPAIGN = "campaign", "Campaign"
        SUBMISSION = "submission", "Submission"
        RESERVATION = "reservation", "Reservation"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    trigger = models.CharField(max_length=40, choices=Trigger.choices, db_index=True)
    applies_to = models.CharField(max_length=20, choices=AppliesTo.choices, db_index=True)
    conditions = models.JSONField(default=dict, help_text="Trigger-specific conditions, e.g. {\"hours_past_deadline\": 24}")
    actions = models.JSONField(default=list, help_text="Ordered list of {\"type\": \"...\", \"params\": {...}}")
    is_active = models.BooleanField(default=True, db_index=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    runs_count = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="workflow_rules_created")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("is_active", "trigger")), models.Index(fields=("applies_to", "is_active"))]

    def __str__(self):
        return f"{self.name} ({self.trigger})"


class WorkflowExecutionLog(models.Model):
    """Idempotent record of a workflow rule execution against a target."""

    class Status(models.TextChoices):
        SUCCEEDED = "succeeded", "Succeeded"
        SKIPPED = "skipped", "Skipped"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    rule = models.ForeignKey(WorkflowRule, on_delete=models.CASCADE, related_name="executions")
    target_model = models.CharField(max_length=60)
    target_id = models.UUIDField()
    action = models.CharField(max_length=60)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SUCCEEDED, db_index=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("rule", "created_at")), models.Index(fields=("target_model", "target_id"))]
        constraints = [
            models.UniqueConstraint(
                fields=["rule", "target_model", "target_id", "action"],
                name="unique_workflow_execution_per_rule_target_action",
            )
        ]

    def __str__(self):
        return f"{self.rule.name} → {self.action} on {self.target_model} {self.target_id} ({self.status})"
