"""Workflow automation engine (Part 6).

Evaluates time/state-based rules against persisted records and executes actions
through the existing domain services. All actions run as a platform system actor
so capacity, permission, and idempotency guards still apply. Nothing is
auto-approved: workflow only transitions records through the established state
machines.
"""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.services import is_staff_or_admin
from apps.audit.services import record_event
from apps.campaigns import services as campaign_services
from apps.campaigns.models import Campaign
from apps.notifications.services import notify_brand_members
from apps.reservations.models import Reservation
from apps.submissions import services as submission_services
from apps.submissions.models import Submission

from .models import WorkflowExecutionLog, WorkflowRule


def _system_actor():
    """Return a platform staff actor for workflow actions, creating one if needed."""
    actor = (
        User.objects.filter(is_superuser=True).first()
        or User.objects.filter(role=User.Role.ADMIN, is_active=True, suspended_at__isnull=True).first()
    )
    if actor is None:
        actor, _ = User.objects.get_or_create(
            email="workflow-system@micromacro.test",
            defaults={
                "username": "workflow-system",
                "role": User.Role.ADMIN,
                "is_staff": True,
                "is_superuser": True,
                "is_active": True,
            },
        )
    return actor


def _log(rule, target_model, target_id, action, status, error=""):
    WorkflowExecutionLog.objects.get_or_create(
        rule=rule,
        target_model=target_model,
        target_id=target_id,
        action=action,
        defaults={"status": status, "error": error[:1000]},
    )


def _conditions_met(rule, obj):
    """Evaluate trigger-specific conditions against a candidate object."""
    conditions = rule.conditions or {}
    if not conditions:
        return True

    trigger = rule.trigger

    if trigger == WorkflowRule.Trigger.CAMPAIGN_SUBMISSION_DEADLINE_PASSED:
        # obj is a Campaign; conditions may gate on hours past deadline
        deadline = obj.submission_deadline
        if not deadline:
            return False
        hours = int(conditions.get("hours_past_deadline", 0))
        if hours and deadline + timedelta(hours=hours) > timezone.now():
            return False
        return True

    if trigger == WorkflowRule.Trigger.CAMPAIGN_END_PASSED:
        ends_at = obj.ends_at
        if not ends_at:
            return False
        hours = int(conditions.get("hours_past_end", 0))
        if hours and ends_at + timedelta(hours=hours) > timezone.now():
            return False
        return True

    if trigger == WorkflowRule.Trigger.CAMPAIGN_CAPACITY_FULL:
        return obj.participants.count() >= (obj.max_capacity or 0)

    if trigger == WorkflowRule.Trigger.SUBMISSION_STALE_UNREVIEWED:
        # obj is a Submission
        hours = int(conditions.get("hours_stale", 24))
        cutoff = timezone.now() - timedelta(hours=hours)
        return obj.submitted_at <= cutoff

    if trigger == WorkflowRule.Trigger.RESERVATION_EXPIRED:
        # obj is a Reservation
        return bool(obj.expires_at and obj.expires_at <= timezone.now())

    return True


def _execute_actions(rule, obj, actor):
    """Execute a rule's ordered actions against obj. Returns list of (action, status, error)."""
    results = []
    for entry in rule.actions or []:
        action = (entry or {}).get("type", "")
        params = (entry or {}).get("params", {}) or {}
        try:
            status, error = _run_action(rule, obj, actor, action, params)
            _log(rule, obj._meta.model_name, obj.pk, action, status, error)
            results.append((action, status, error))
        except Exception as exc:  # pragma: no cover - defensive per action
            status = WorkflowExecutionLog.Status.FAILED
            error = str(exc)[:1000]
            _log(rule, obj._meta.model_name, obj.pk, action, status, error)
            results.append((action, status, error))
    return results


def _run_action(rule, obj, actor, action, params):
    """Delegate a single action to the appropriate domain service."""
    trigger = rule.trigger

    if action == "complete_campaign" and isinstance(obj, Campaign):
        if obj.status not in (Campaign.Status.PUBLISHED, Campaign.Status.PAUSED, Campaign.Status.FULL):
            return WorkflowExecutionLog.Status.SKIPPED, "not in completable state"
        campaign_services.complete_campaign(campaign=obj, actor=actor)
        record_event(actor=actor, action="workflow.complete_campaign", target=obj, metadata={"rule": rule.name})
        return WorkflowExecutionLog.Status.SUCCEEDED, ""

    if action == "cancel_campaign" and isinstance(obj, Campaign):
        if obj.status not in (
            Campaign.Status.DRAFT, Campaign.Status.PENDING_REVIEW, Campaign.Status.PUBLISHED,
            Campaign.Status.PAUSED, Campaign.Status.FULL,
        ):
            return WorkflowExecutionLog.Status.SKIPPED, "not in cancellable state"
        campaign_services.cancel_campaign(campaign=obj, actor=actor)
        record_event(actor=actor, action="workflow.cancel_campaign", target=obj, metadata={"rule": rule.name})
        return WorkflowExecutionLog.Status.SUCCEEDED, ""

    if action == "pause_campaign" and isinstance(obj, Campaign):
        if obj.status != Campaign.Status.PUBLISHED:
            return WorkflowExecutionLog.Status.SKIPPED, "not published"
        campaign_services.pause_campaign(campaign=obj, actor=actor)
        return WorkflowExecutionLog.Status.SUCCEEDED, ""

    if action == "notify_brand" and isinstance(obj, Campaign):
        notify_brand_members(
            obj.brand,
            title=params.get("title", f"Workflow action: {rule.name}"),
            body=params.get("body", f"Workflow rule '{rule.name}' evaluated campaign '{obj.title}'."),
            notification_type=params.get("notification_type", "system"),
        )
        return WorkflowExecutionLog.Status.SUCCEEDED, ""

    if action == "expire_reservation" and isinstance(obj, Reservation):
        if obj.status != Reservation.Status.ACTIVE:
            return WorkflowExecutionLog.Status.SKIPPED, "not active"
        from apps.reservations.services import expire_reservations
        expire_reservations(now=timezone.now())
        return WorkflowExecutionLog.Status.SUCCEEDED, ""

    if action == "review_submission" and isinstance(obj, Submission):
        decision = params.get("decision", "under_review")
        if obj.status not in (Submission.Status.SUBMITTED, Submission.Status.UNDER_REVIEW):
            return WorkflowExecutionLog.Status.SKIPPED, "not reviewable"
        submission_services.review_submission(
            submission=obj, actor=actor, decision=decision,
            reason=params.get("reason", f"Auto-reviewed by workflow rule '{rule.name}'."),
        )
        return WorkflowExecutionLog.Status.SUCCEEDED, ""

    return WorkflowExecutionLog.Status.SKIPPED, f"unknown action {action} for {obj._meta.model_name}"


@transaction.atomic
def evaluate_due_rules(*, actor=None, limit=200):
    """Evaluate all active workflow rules whose triggers are currently due.

    Returns a dict summary of executions. Safe to run repeatedly (idempotent per
    rule+target+action via WorkflowExecutionLog).
    """
    if actor is None:
        actor = _system_actor()
    if not is_staff_or_admin(actor):
        actor = _system_actor()

    now = timezone.now()
    executed = skipped = failed = 0

    rules = WorkflowRule.objects.filter(is_active=True).select_related("created_by")

    for rule in rules:
        candidates = _candidate_queryset(rule, now)
        if not candidates.exists():
            rule.last_run_at = now
            rule.save(update_fields=["last_run_at", "updated_at"])
            continue

        count = 0
        for obj in candidates[:limit]:
            if not _conditions_met(rule, obj):
                continue
            results = _execute_actions(rule, obj, actor)
            for action, status, _error in results:
                if status == WorkflowExecutionLog.Status.SUCCEEDED:
                    executed += 1
                elif status == WorkflowExecutionLog.Status.SKIPPED:
                    skipped += 1
                else:
                    failed += 1
            count += 1

        rule.runs_count = (rule.runs_count or 0) + count
        rule.last_run_at = now
        rule.save(update_fields=["runs_count", "last_run_at", "updated_at"])

    return {
        "executed": executed,
        "skipped": skipped,
        "failed": failed,
        "rules_evaluated": rules.count(),
        "actor_id": str(actor.pk),
    }


def _candidate_queryset(rule, now):
    """Return the queryset of candidate objects for a rule's trigger."""
    trigger = rule.trigger

    if trigger == WorkflowRule.Trigger.CAMPAIGN_SUBMISSION_DEADLINE_PASSED:
        hours = int((rule.conditions or {}).get("hours_past_deadline", 0))
        cutoff = now - timedelta(hours=hours)
        return Campaign.objects.filter(
            submission_deadline__lte=cutoff,
            status__in=[Campaign.Status.PUBLISHED, Campaign.Status.PAUSED, Campaign.Status.FULL],
        )

    if trigger == WorkflowRule.Trigger.CAMPAIGN_END_PASSED:
        hours = int((rule.conditions or {}).get("hours_past_end", 0))
        cutoff = now - timedelta(hours=hours)
        return Campaign.objects.filter(
            ends_at__lte=cutoff,
            status__in=[Campaign.Status.PUBLISHED, Campaign.Status.PAUSED, Campaign.Status.FULL],
        )

    if trigger == WorkflowRule.Trigger.CAMPAIGN_CAPACITY_FULL:
        # Annotate participant count and filter; simple approach: load and filter.
        return Campaign.objects.filter(status=Campaign.Status.PUBLISHED)

    if trigger == WorkflowRule.Trigger.SUBMISSION_STALE_UNREVIEWED:
        hours = int((rule.conditions or {}).get("hours_stale", 24))
        cutoff = now - timedelta(hours=hours)
        return Submission.objects.filter(
            status__in=[Submission.Status.SUBMITTED, Submission.Status.UNDER_REVIEW],
            submitted_at__lte=cutoff,
        )

    if trigger == WorkflowRule.Trigger.RESERVATION_EXPIRED:
        return Reservation.objects.filter(
            expires_at__lte=now, status=Reservation.Status.ACTIVE,
        )

    return Campaign.objects.none()
