from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from apps.audit.services import record_event
from apps.brands.permissions import require_brand_permission
from apps.campaigns.models import Campaign
from apps.notifications.services import notify_brand_members
from .models import Proposal, ProposalLineItem, ProposalRevision


def _perm(actor, brand):
    if not (actor.is_superuser or actor.role == "admin"):
        require_brand_permission(actor, brand, "crm")


def _snapshot(p):
    return {"title": p.title, "objectives": p.objectives, "strategy": p.strategy, "creator_quantity": p.creator_quantity, "currency": p.currency, "tax_rate": str(p.tax_rate), "valid_until": p.valid_until.isoformat() if p.valid_until else None, "line_items": [{"description": li.description, "quantity": str(li.quantity), "unit_price": str(li.unit_price)} for li in p.line_items.all()], "total": str(p.total)}


@transaction.atomic
def create_proposal(*, brand, actor, proposal_data, line_items=None):
    _perm(actor, brand)
    proposal_data.pop("brand", None); proposal_data.pop("status", None); proposal_data.pop("reference", None)
    proposal = Proposal.objects.create(brand=brand, preparer=actor, **proposal_data)
    for li in (line_items or []):
        ProposalLineItem.objects.create(proposal=proposal, **li)
    ProposalRevision.objects.create(proposal=proposal, actor=actor, snapshot=_snapshot(proposal), note="Initial draft")
    record_event(actor=actor, action="proposal.created", target=proposal)
    return proposal


@transaction.atomic
def save_revision(*, proposal, actor, note="", **changes):
    _perm(actor, proposal.brand)
    if proposal.status in (Proposal.Status.ACCEPTED, Proposal.Status.DECLINED, Proposal.Status.EXPIRED, Proposal.Status.CANCELLED):
        raise ValidationError("Closed proposals cannot be revised.")
    ProposalRevision.objects.create(proposal=proposal, actor=actor, snapshot=_snapshot(proposal), note=note or "Revision")
    changes.pop("brand", None); changes.pop("status", None)
    for k, v in changes.items():
        setattr(proposal, k, v)
    proposal.save()
    record_event(actor=actor, action="proposal.revised", target=proposal)
    return proposal


@transaction.atomic
def send_proposal(*, proposal, actor):
    _perm(actor, proposal.brand)
    if proposal.status not in (Proposal.Status.DRAFT, Proposal.Status.REVISION_REQUESTED):
        raise ValidationError("Only draft/revision-requested proposals can be sent.")
    proposal.status = Proposal.Status.SENT
    proposal.save(update_fields=["status", "updated_at"])
    if proposal.lead and proposal.lead.status not in ("won", "lost"):
        proposal.lead.status = LeadPending(proposal)
        proposal.lead.save(update_fields=["status", "updated_at"])
    record_event(actor=actor, action="proposal.sent", target=proposal)
    notify_brand_members(proposal.brand, title="Proposal sent", body=f"'{proposal.title}' was marked sent (in-app record; no external email is claimed).", notification_type="proposal", related=proposal)
    return proposal


def LeadPending(p):
    return "proposal_sent"


@transaction.atomic
def accept_proposal(*, proposal, actor):
    _perm(actor, proposal.brand)
    if proposal.status not in (Proposal.Status.SENT, Proposal.Status.VIEWED, Proposal.Status.REVISION_REQUESTED):
        raise ValidationError("Proposal is not acceptable in its current state.")
    proposal.status = Proposal.Status.ACCEPTED
    proposal.save(update_fields=["status", "updated_at"])
    ProposalRevision.objects.create(proposal=proposal, actor=actor, snapshot=_snapshot(proposal), note="Accepted")
    # Conversion foundation: create a DRAFT campaign only. Never auto-publish.
    qty = proposal.creator_quantity or 1
    reward = (proposal.subtotal / Decimal(qty)).quantize(Decimal("0.01")) if qty else Decimal("0.00")
    campaign = Campaign.objects.create(
        brand=proposal.brand, created_by=actor, title=proposal.title,
        description=proposal.objectives, objective=proposal.objectives, brief=(proposal.strategy or ""),
        platforms=proposal.platforms or [], total_budget=proposal.total, currency=proposal.currency,
        max_capacity=qty, reward_per_creator=reward,
        required_deliverables=[{"title": "Proposal deliverable", "type": "video", "description": proposal.deliverables_summary or ""}] if proposal.deliverables_summary else [],
        status=Campaign.Status.DRAFT,
    )
    proposal.converted_campaign = campaign
    proposal.save(update_fields=["converted_campaign", "updated_at"])
    record_event(actor=actor, action="proposal.accepted_converted_to_draft", target=proposal, metadata={"campaign_id": str(campaign.pk), "published": False})
    return campaign


def decline_proposal(*, proposal, actor):
    _perm(actor, proposal.brand)
    proposal.status = Proposal.Status.DECLINED
    proposal.save(update_fields=["status", "updated_at"])
    record_event(actor=actor, action="proposal.declined", target=proposal)
    return proposal


def expire_proposals(now=None):
    now = now or timezone.now()
    qs = Proposal.objects.filter(status__in=[Proposal.Status.SENT, Proposal.Status.VIEWED, Proposal.Status.DRAFT], valid_until__isnull=False, valid_until__lt=now)
    count = qs.update(status=Proposal.Status.EXPIRED, updated_at=now)
    return count
