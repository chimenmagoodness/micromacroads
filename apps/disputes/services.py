from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from apps.accounts.services import is_staff_or_admin
from apps.audit.services import record_event
from apps.brands.permissions import has_brand_permission
from apps.notifications.services import notify
from .models import Dispute


@transaction.atomic
def open_dispute(*, category, opened_by, description, related=None, respondent=None, evidence_references=None):
    if opened_by.suspended_at or not opened_by.is_active:
        raise PermissionDenied("Suspended accounts cannot open disputes.")
    if not (description or "").strip():
        raise ValidationError("Dispute description is required.")
    dispute = Dispute.objects.create(
        category=category, opened_by=opened_by, respondent=respondent, description=description,
        evidence_references=evidence_references or [],
        related_type=related._meta.label if related is not None else "",
        related_id=str(related.pk) if related is not None else "",
    )
    record_event(actor=opened_by, action="dispute.opened", target=dispute)
    if respondent:
        notify(recipient=respondent, title="Dispute opened", body=description[:300], notification_type="dispute", related=dispute)
    return dispute


@transaction.atomic
def resolve_dispute(*, dispute, actor, decision, decision_reason, assigned_reviewer=None):
    if not is_staff_or_admin(actor):
        raise PermissionDenied("Only platform staff/admin may decide disputes.")
    if not decision.strip() or not decision_reason.strip():
        raise ValidationError("Decision and reason are required.")
    dispute.status = Dispute.Status.RESOLVED
    dispute.decision = decision
    dispute.decision_reason = decision_reason
    dispute.resolved_at = timezone.now()
    if assigned_reviewer:
        dispute.assigned_reviewer = assigned_reviewer
    dispute.save(update_fields=["status", "decision", "decision_reason", "resolved_at", "assigned_reviewer", "updated_at"])
    record_event(actor=actor, action="dispute.resolved", target=dispute, metadata={"decision": decision})
    for party in [dispute.opened_by, dispute.respondent]:
        if party:
            notify(recipient=party, title="Dispute decision recorded", body=f"{decision}: {decision_reason}", notification_type="dispute", related=dispute)
    return dispute
