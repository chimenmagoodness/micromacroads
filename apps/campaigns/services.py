from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from apps.audit.services import record_event
from apps.brands.permissions import has_brand_permission, require_brand_permission
from .models import Campaign, CampaignVersion


def _iso(v):
    return v.isoformat() if v is not None and hasattr(v, "isoformat") else v


def snapshot_campaign(campaign):
    return {
        "title": campaign.title, "campaign_type": campaign.campaign_type,
        "reward_per_creator": str(campaign.reward_per_creator), "currency": campaign.currency,
        "total_budget": str(campaign.total_budget), "max_capacity": campaign.max_capacity,
        "required_deliverables": campaign.required_deliverables,
        "minimum_views": campaign.minimum_views, "minimum_likes": campaign.minimum_likes,
        "minimum_comments": campaign.minimum_comments, "minimum_shares": campaign.minimum_shares,
        "additional_requirements": campaign.additional_requirements,
        "application_opens": _iso(campaign.application_opens), "application_closes": _iso(campaign.application_closes),
        "submission_deadline": _iso(campaign.submission_deadline), "starts_at": _iso(campaign.starts_at), "ends_at": _iso(campaign.ends_at),
        "platforms": campaign.platforms, "creator_categories": campaign.creator_categories,
        "brief": campaign.brief, "content_guidelines": campaign.content_guidelines,
        "prohibited_content": campaign.prohibited_content, "brand_safety_rules": campaign.brand_safety_rules,
        "licensing_terms": campaign.licensing_terms, "review_policy": campaign.review_policy,
        "reservation_hold_hours": campaign.reservation_hold_hours,
    }


def ensure_version(campaign, actor=None):
    if campaign.current_version_id:
        return campaign.current_version
    with transaction.atomic():
        locked = Campaign.objects.select_for_update().get(pk=campaign.pk)
        if locked.current_version_id:
            return locked.current_version
        version = CampaignVersion.objects.create(campaign=locked, version_no=1, terms_version_label="v1", snapshot=snapshot_campaign(locked), created_by=actor)
        locked.current_version = version
        locked.terms_version_label = "v1"
        locked.save(update_fields=["current_version", "terms_version_label", "updated_at"])
        return version


def create_new_version(campaign, actor=None):
    last = campaign.versions.order_by("-version_no").first()
    n = (last.version_no + 1) if last else 1
    version = CampaignVersion.objects.create(campaign=campaign, version_no=n, terms_version_label=f"v{n}", snapshot=snapshot_campaign(campaign), created_by=actor)
    campaign.current_version = version
    campaign.terms_version_label = version.terms_version_label
    campaign.save(update_fields=["current_version", "terms_version_label", "updated_at"])
    return version


MATERIAL_FIELDS = {"reward_per_creator", "currency", "minimum_views", "minimum_likes", "minimum_comments", "minimum_shares", "required_deliverables", "submission_deadline", "application_opens", "application_closes", "licensing_terms", "content_guidelines", "prohibited_content", "brand_safety_rules", "max_capacity"}


def publish_readiness(campaign):
    errors = []
    if not campaign.title.strip():
        errors.append("Title is required.")
    if campaign.brand_id is None:
        errors.append("Owning brand is required.")
    if not campaign.max_capacity or campaign.max_capacity < 1:
        errors.append("Maximum creator capacity must be at least 1.")
    if not campaign.currency or len(campaign.currency) != 3:
        errors.append("A 3-letter currency is required.")
    if (campaign.reward_per_creator or Decimal("0")) <= 0:
        errors.append("Reward per creator must be greater than zero to publish.")
    if campaign.total_budget and campaign.reward_per_creator and campaign.total_budget < campaign.reward_per_creator * campaign.max_capacity:
        errors.append("Total budget is less than reward × capacity.")
    if not campaign.required_deliverables:
        errors.append("At least one required deliverable template is needed. Supply required_deliverables as a list of {title,type,platform}.")
    if not campaign.submission_deadline:
        errors.append("Submission deadline is required.")
    if campaign.application_opens and campaign.application_closes and campaign.application_closes <= campaign.application_opens:
        errors.append("Application closing must be after opening.")
    return errors


def _require_campaign_perm(actor, campaign):
    if actor and (actor.is_superuser or getattr(actor, "role", "") == "admin"):
        return
    require_brand_permission(actor, campaign.brand, "campaigns")


@transaction.atomic
def create_campaign(*, brand, actor, **data):
    if not (actor and (actor.is_superuser or getattr(actor, "role", "") == "admin")):
        require_brand_permission(actor, brand, "campaigns")
    data.pop("brand", None); data.pop("status", None); data.pop("created_by", None)
    # Ignore any client-supplied protected fields
    for f in ("public_reference", "current_version", "terms_version_label"):
        data.pop(f, None)
    campaign = Campaign.objects.create(brand=brand, created_by=actor, **data)
    record_event(actor=actor, action="campaign.created", target=campaign, metadata={"brand_id": str(brand.pk)})
    return campaign


@transaction.atomic
def update_campaign(*, campaign, actor, **data):
    _require_campaign_perm(actor, campaign)
    if campaign.status in (Campaign.Status.COMPLETED, Campaign.Status.ARCHIVED):
        raise PermissionDenied("Completed/archived campaigns cannot be edited.")
    changed_material = any(k in MATERIAL_FIELDS and str(getattr(campaign, k)) != str(v) for k, v in data.items())
    has_participants = campaign.participants.exists()
    for f in ("brand", "status", "public_reference", "current_version", "created_by"):
        data.pop(f, None)
    for k, v in data.items():
        setattr(campaign, k, v)
    campaign.save()
    if changed_material and (campaign.current_version_id or has_participants):
        create_new_version(campaign, actor)
        record_event(actor=actor, action="campaign.terms_versioned", target=campaign, metadata={"changed_material": True, "has_participants": has_participants})
    else:
        record_event(actor=actor, action="campaign.updated", target=campaign)
    return campaign


@transaction.atomic
def submit_for_review(*, campaign, actor):
    _require_campaign_perm(actor, campaign)
    if campaign.status != Campaign.Status.DRAFT:
        raise ValidationError("Only draft campaigns can be submitted for review.")
    errors = publish_readiness(campaign)
    if errors:
        raise ValidationError("; ".join(errors))
    campaign.status = Campaign.Status.PENDING_REVIEW
    campaign.save(update_fields=["status", "updated_at"])
    record_event(actor=actor, action="campaign.submitted_for_review", target=campaign)
    return campaign


@transaction.atomic
def publish_campaign(*, campaign, actor):
    from apps.accounts.services import is_staff_or_admin
    if not is_staff_or_admin(actor):
        # Brand owner may publish own ready campaign only if platform allows self-publish:
        # require staff review by default; brand submit -> staff publish.
        raise PermissionDenied("Campaign publication requires Platform Admin/Staff review.")
    errors = publish_readiness(campaign)
    if errors:
        raise ValidationError("; ".join(errors))
    if campaign.status not in (Campaign.Status.PENDING_REVIEW, Campaign.Status.DRAFT):
        raise ValidationError("Campaign is not awaiting publication.")
    ensure_version(campaign, actor)
    campaign.status = Campaign.Status.PUBLISHED
    campaign.save(update_fields=["status", "updated_at"])
    record_event(actor=actor, action="campaign.published", target=campaign, metadata={"terms_version": campaign.terms_version_label})
    return campaign


def _transition(campaign, actor, allowed, target_status, action):
    _require_campaign_perm(actor, campaign)
    if campaign.status not in allowed:
        raise ValidationError(f"Cannot {action} a campaign in status {campaign.status}.")
    campaign.status = target_status
    campaign.save(update_fields=["status", "updated_at"])
    record_event(actor=actor, action=f"campaign.{action}", target=campaign)
    return campaign


def pause_campaign(*, campaign, actor):
    if campaign.status == Campaign.Status.FULL:
        raise ValidationError("Full campaign cannot be paused directly; complete or cancel it.")
    return _transition(campaign, actor, (Campaign.Status.PUBLISHED,), Campaign.Status.PAUSED, "paused")


def resume_campaign(*, campaign, actor):
    return _transition(campaign, actor, (Campaign.Status.PAUSED,), Campaign.Status.PUBLISHED, "resumed")


def complete_campaign(*, campaign, actor):
    return _transition(campaign, actor, (Campaign.Status.PUBLISHED, Campaign.Status.PAUSED, Campaign.Status.FULL), Campaign.Status.COMPLETED, "completed")


def cancel_campaign(*, campaign, actor):
    return _transition(campaign, actor, (Campaign.Status.DRAFT, Campaign.Status.PENDING_REVIEW, Campaign.Status.PUBLISHED, Campaign.Status.PAUSED, Campaign.Status.FULL), Campaign.Status.CANCELLED, "cancelled")


def archive_campaign(*, campaign, actor):
    return _transition(campaign, actor, (Campaign.Status.COMPLETED, Campaign.Status.CANCELLED, Campaign.Status.DRAFT), Campaign.Status.ARCHIVED, "archived")
