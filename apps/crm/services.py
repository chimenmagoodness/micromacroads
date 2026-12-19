from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone
from apps.audit.services import record_event
from apps.brands.permissions import require_brand_permission
from apps.notifications.services import notify_brand_members
from .models import Contact, Lead, LeadActivity


def _perm(actor, brand):
    if not (actor.is_superuser or actor.role == "admin"):
        require_brand_permission(actor, brand, "crm")


@transaction.atomic
def create_lead(*, brand, actor, lead_data, contact_data=None):
    _perm(actor, brand)
    lead_data.pop("brand", None); lead_data.pop("is_client", None)
    lead = Lead.objects.create(brand=brand, **lead_data)
    if contact_data:
        contact_data.pop("brand", None); contact_data.pop("lead", None)
        Contact.objects.create(brand=brand, lead=lead, **contact_data)
    LeadActivity.objects.create(brand=brand, lead=lead, actor=actor, activity_type="created", description="Lead created")
    record_event(actor=actor, action="crm.lead_created", target=lead)
    return lead


@transaction.atomic
def add_activity(*, lead, actor, description="", activity_type="note", follow_up_date=None):
    _perm(actor, lead.brand)
    activity = LeadActivity.objects.create(brand=lead.brand, lead=lead, actor=actor, activity_type=activity_type, description=description, follow_up_date=follow_up_date)
    if follow_up_date and not lead.follow_up_date:
        lead.follow_up_date = follow_up_date
        lead.save(update_fields=["follow_up_date", "updated_at"])
    return activity


@transaction.atomic
def change_stage(*, lead, actor, new_status):
    _perm(actor, lead.brand)
    if new_status not in Lead.PipelineStage.values:
        raise ValidationError("Unknown pipeline stage.")
    lead.status = new_status
    if new_status == Lead.PipelineStage.WON and not lead.is_client:
        lead.is_client = True
        lead.converted_at = timezone.now()
    lead.save(update_fields=["status", "is_client", "converted_at", "updated_at"])
    LeadActivity.objects.create(brand=lead.brand, lead=lead, actor=actor, activity_type="stage_change", description=f"Stage -> {new_status}")
    record_event(actor=actor, action="crm.stage_changed", target=lead, metadata={"to": new_status})
    return lead


def assign_lead(*, lead, actor, assignee):
    _perm(actor, lead.brand)
    lead.assigned_to = assignee
    lead.save(update_fields=["assigned_to", "updated_at"])
    record_event(actor=actor, action="crm.lead_assigned", target=lead, metadata={"assignee_id": str(assignee.pk) if assignee else None})
    return lead


def crm_pipeline_report(*, brand):
    """Brand growth intelligence: CRM pipeline conversion and value from actual records.

    Never invents value; estimated_value comes from lead records only.
    """
    from decimal import Decimal
    leads = Lead.objects.filter(brand=brand)
    total = leads.count()
    won = leads.filter(status=Lead.PipelineStage.WON)
    lost = leads.filter(status=Lead.PipelineStage.LOST)
    won_value = sum((l.estimated_value for l in won), Decimal("0"))
    pipeline_value = sum((l.estimated_value for l in leads.exclude(status__in=[Lead.PipelineStage.WON, Lead.PipelineStage.LOST])), Decimal("0"))
    converted = won.count()
    conversion_rate = (Decimal(converted) / Decimal(total) * Decimal("100")) if total else Decimal("0")
    stage_distribution = list(leads.values("status").annotate(count=models.Count("id")).order_by("status"))
    overdue = leads.filter(
        follow_up_date__isnull=False, follow_up_date__lt=timezone.now(),
        status__in=[Lead.PipelineStage.NEW, Lead.PipelineStage.CONTACTED, Lead.PipelineStage.INTERESTED, Lead.PipelineStage.PROPOSAL_SENT, Lead.PipelineStage.NEGOTIATION],
    )
    return {
        "brand_id": str(brand.pk),
        "leads_total": total,
        "won": converted,
        "lost": lost.count(),
        "conversion_rate": conversion_rate.quantize(Decimal("0.01")) if total else Decimal("0.00"),
        "won_value": str(won_value),
        "open_pipeline_value": str(pipeline_value),
        "stage_distribution": [{"stage": r["status"], "count": r["count"]} for r in stage_distribution],
        "overdue_followups": overdue.count(),
        "overdue_lead_ids": [str(l.pk) for l in overdue[:50]],
        "note": "Values are lead estimated_value records only; not projected revenue.",
    }


def flag_overdue_followups(*, brand=None, actor=None):
    """Surface leads whose follow-up date has passed and notify brand members.

    Returns the list of flagged lead IDs. Notification is best-effort.
    """
    from django.db.models import Q
    qs = Lead.objects.filter(
        follow_up_date__isnull=False, follow_up_date__lt=timezone.now(),
        status__in=[Lead.PipelineStage.NEW, Lead.PipelineStage.CONTACTED, Lead.PipelineStage.INTERESTED, Lead.PipelineStage.PROPOSAL_SENT, Lead.PipelineStage.NEGOTIATION],
    )
    if brand is not None:
        qs = qs.filter(brand=brand)
    flagged = []
    for lead in qs:
        flagged.append(str(lead.pk))
        try:
            notify_brand_members(
                lead.brand,
                title="CRM follow-up overdue",
                body=f"Lead '{lead.company_name}' follow-up was due {lead.follow_up_date.isoformat()}.",
                notification_type="crm",
                related=lead,
                permission="crm",
            )
        except Exception:
            import logging
            logging.getLogger(__name__).warning("Could not notify overdue lead %s", lead.pk, exc_info=True)
    return flagged
