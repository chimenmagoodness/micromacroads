"""Campaign templates, recurring schedules, bulk invitations and workflow automation (Part 6)."""
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.audit.services import record_event
from apps.campaigns.models import Campaign, CampaignTemplate, RecurringCampaignSchedule
from apps.creators.models import CreatorProfile
from apps.reservations.models import Participant, Reservation
from apps.reservations.services import ensure_version, snapshot_campaign


def _as_decimal(value):
    if value is None or value == "":
        return Decimal("0")
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal("0")


def _config_map(template_config: dict) -> dict:
    """Map template config keys to Campaign fields, preserving Campaign semantics."""
    mapping = {
        "campaign_type": "campaign_type",
        "platforms": "platforms",
        "creator_categories": "creator_categories",
        "required_deliverables": "required_deliverables",
        "content_guidelines": "content_guidelines",
        "prohibited_content": "prohibited_content",
        "minimum_views": "minimum_views",
        "minimum_likes": "minimum_likes",
        "minimum_comments": "minimum_comments",
        "minimum_shares": "minimum_shares",
        "reward_per_creator": "reward_per_creator",
        "max_capacity": "max_capacity",
        "currency": "currency",
        "target_audience": "target_audience",
        "objective": "objective",
        "description": "description",
        "brief": "brief",
        "brand_safety_rules": "brand_safety_rules",
        "review_policy": "review_policy",
        "additional_requirements": "additional_requirements",
    }
    return {mapping[k]: v for k, v in template_config.items() if k in mapping}


@transaction.atomic
def create_campaign_from_template(*, brand, template: CampaignTemplate, title=None, overrides=None, actor=None, status=None, starts_at=None, ends_at=None):
    """Create a Campaign from a template. Financials are not copied (funding still required)."""
    overrides = overrides or {}
    base = dict(_config_map(template.config or {}))
    base.update(overrides)
    campaign = Campaign(
        brand=brand,
        created_by=actor,
        title=title or f"{template.name} — {timezone.localdate().isoformat()}",
        description=base.get("description", ""),
        objective=base.get("objective", ""),
        campaign_type=base.get("campaign_type", Campaign.Type.PERFORMANCE),
        platforms=base.get("platforms", []),
        creator_categories=base.get("creator_categories", []),
        brief=base.get("brief", ""),
        content_guidelines=base.get("content_guidelines", ""),
        required_deliverables=base.get("required_deliverables", []),
        prohibited_content=base.get("prohibited_content", ""),
        brand_safety_rules=base.get("brand_safety_rules", ""),
        review_policy=base.get("review_policy", ""),
        additional_requirements=base.get("additional_requirements", {}),
        target_audience=base.get("target_audience", ""),
        total_budget=_as_decimal(base.get("total_budget")),
        currency=base.get("currency", "NGN"),
        max_capacity=int(_as_decimal(base.get("max_capacity"))),
        reward_per_creator=_as_decimal(base.get("reward_per_creator")),
        minimum_views=int(_as_decimal(base.get("minimum_views"))),
        minimum_likes=int(_as_decimal(base.get("minimum_likes"))),
        minimum_comments=int(_as_decimal(base.get("minimum_comments"))),
        minimum_shares=int(_as_decimal(base.get("minimum_shares"))),
        starts_at=starts_at,
        ends_at=ends_at,
        status=status or Campaign.Status.DRAFT,
    )
    campaign.save()  # save() generates slug/public_reference
    record_event(actor=actor, action="campaign.created_from_template", target=campaign, metadata={"template": template.name})
    return campaign


@transaction.atomic
def create_recurring_campaign(*, schedule: RecurringCampaignSchedule, occurrence_index: int = 1, actor=None):
    """Generate one campaign occurrence from a schedule/template. Idempotent on schedule+occurrence."""
    from apps.campaigns.models import Campaign as _C
    if RecurringCampaignSchedule.objects.filter(pk=schedule.pk).exists() is False:
        raise ValueError("Schedule not found.")
    # Idempotency: a deterministic public reference per occurrence prevents duplicates.
    ref = f"RCV-{schedule.pk}-{occurrence_index}"
    existing = _C.objects.filter(public_reference=ref).first()
    if existing:
        return existing
    if schedule.template:
        template = schedule.template
        overrides = dict(schedule.campaign_config or {})
        # Include schedule-specific overrides but keep template baseline.
        config = dict(template.config or {})
        config.update(overrides)
        campaign = create_campaign_from_template(
            brand=schedule.brand, template=template,
            title=overrides.get("title") or f"{schedule.name} #{occurrence_index}",
            overrides=overrides, actor=actor, status=Campaign.Status.DRAFT,
        )
    else:
        campaign = Campaign(
            brand=schedule.brand, created_by=actor,
            title=schedule.campaign_config.get("title") or f"{schedule.name} #{occurrence_index}",
            description=schedule.campaign_config.get("description", ""),
            objective=schedule.campaign_config.get("objective", ""),
            campaign_type=schedule.campaign_config.get("campaign_type", Campaign.Type.PERFORMANCE),
            platforms=schedule.campaign_config.get("platforms", []),
            creator_categories=schedule.campaign_config.get("creator_categories", []),
            brief=schedule.campaign_config.get("brief", ""),
            content_guidelines=schedule.campaign_config.get("content_guidelines", ""),
            required_deliverables=schedule.campaign_config.get("required_deliverables", []),
            prohibited_content=schedule.campaign_config.get("prohibited_content", ""),
            total_budget=_as_decimal(schedule.campaign_config.get("total_budget")),
            currency=schedule.campaign_config.get("currency", "NGN"),
            max_capacity=int(_as_decimal(schedule.campaign_config.get("max_capacity"))),
            reward_per_creator=_as_decimal(schedule.campaign_config.get("reward_per_creator")),
            minimum_views=int(_as_decimal(schedule.campaign_config.get("minimum_views"))),
            minimum_likes=int(_as_decimal(schedule.campaign_config.get("minimum_likes"))),
            minimum_comments=int(_as_decimal(schedule.campaign_config.get("minimum_comments"))),
            minimum_shares=int(_as_decimal(schedule.campaign_config.get("minimum_shares"))),
            status=Campaign.Status.DRAFT,
        )
        campaign.save()
    # Mark last occurrence
    schedule.last_occurrence_index = occurrence_index
    schedule.last_run_at = timezone.now()
    schedule.save(update_fields=["last_occurrence_index", "last_run_at", "updated_at"])
    return campaign


def _next_occurrence(schedule, after=None):
    """Compute the next run datetime for a schedule frequency."""
    after = after or timezone.now()
    if schedule.frequency == RecurringCampaignSchedule.Frequency.DAILY:
        return after.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    if schedule.frequency == RecurringCampaignSchedule.Frequency.WEEKLY:
        return (after + timedelta(days=7)).replace(hour=0, minute=0, second=0, microsecond=0)
    if schedule.frequency == RecurringCampaignSchedule.Frequency.MONTHLY:
        # approximate: same day next month, clamp to month end
        year = after.year + (1 if after.month == 12 else 0)
        month = 1 if after.month == 12 else after.month + 1
        day = min(after.day, [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
        return datetime(year, month, day, 0, 0, 0, tzinfo=after.tzinfo)
    # yearly
    return datetime(after.year + 1, after.month, after.day, 0, 0, 0, tzinfo=after.tzinfo)


@transaction.atomic
def run_due_recurring_schedules(*, now=None, actor=None, limit=50):
    """Generate campaigns for active schedules whose next_run_at <= now. Returns created campaigns."""
    now = now or timezone.now()
    qs = RecurringCampaignSchedule.objects.filter(is_active=True, next_run_at__lte=now).select_for_update()[:limit]
    created = []
    for schedule in qs:
        if schedule.end_date and now.date() > schedule.end_date:
            schedule.is_active = False
            schedule.save(update_fields=["is_active", "updated_at"])
            continue
        if schedule.max_occurrences and schedule.last_occurrence_index and schedule.last_occurrence_index >= schedule.max_occurrences:
            schedule.is_active = False
            schedule.save(update_fields=["is_active", "updated_at"])
            continue
        occurrence = (schedule.last_occurrence_index or 0) + 1
        campaign = create_recurring_campaign(schedule=schedule, occurrence_index=occurrence, actor=actor)
        created.append(campaign)
        # Advance schedule
        schedule.last_occurrence_index = occurrence
        schedule.next_run_at = _next_occurrence(schedule, now)
        schedule.save(update_fields=["last_occurrence_index", "next_run_at", "updated_at"])
    return created


# --- Bulk invitations ---


@transaction.atomic
def bulk_invite_participants(*, campaign, creator_ids: list, actor=None, capacity_check=True):
    """Invite multiple creators to a published campaign by creating reservations/participants.
    Brand (or staff) may invite; idempotent per (campaign, creator). Respects max_capacity."""
    from apps.brands.permissions import has_brand_permission
    from apps.reservations.models import Reservation
    from apps.reservations.services import ensure_version, snapshot_campaign

    if not creator_ids:
        return {"created": [], "skipped": [], "errors": []}
    is_staff = actor.is_superuser or getattr(actor, "role", "") in ("admin", "staff")
    if not is_staff and not has_brand_permission(actor, campaign.brand, "campaigns"):
        raise PermissionDenied("You do not have permission to invite creators to this campaign.")
    if campaign.status not in (Campaign.Status.PUBLISHED, Campaign.Status.FULL):
        raise ValidationError(f"Campaign is not open for invitations (status={campaign.status}).")

    existing_participants = set(str(cid) for cid in Participant.objects.filter(campaign=campaign).values_list("creator_id", flat=True))
    creators = list(CreatorProfile.objects.filter(pk__in=creator_ids))
    by_id = {str(c.pk): c for c in creators}
    created, skipped, errors = [], [], []
    capacity = campaign.max_capacity
    current_count = Participant.objects.filter(campaign=campaign).count()
    version = ensure_version(campaign, actor)
    snap = snapshot_campaign(campaign)
    for cid in creator_ids:
        key = str(cid)
        creator = by_id.get(key)
        if not creator:
            skipped.append({"creator_id": key, "reason": "not_found"})
            continue
        if key in existing_participants:
            skipped.append({"creator_id": key, "reason": "already_participant"})
            continue
        if capacity_check and current_count >= capacity:
            skipped.append({"creator_id": key, "reason": "capacity_reached"})
            continue
        try:
            expires = timezone.now() + timedelta(hours=campaign.reservation_hold_hours or 48)
            reservation = Reservation.objects.create(
                campaign=campaign, creator=creator, status=Reservation.Status.ACTIVE,
                expires_at=expires, terms_version=version, terms_snapshot=snap,
                eligibility_snapshot={"creator_id": key, "invited_by": str(actor.pk) if actor else None, "checked_at": timezone.now().isoformat()},
                idempotency_key=f"bulk-{campaign.pk}-{key}"[:120],
            )
            participant = Participant.objects.create(
                campaign=campaign, creator=creator, reservation=reservation,
                terms_snapshot=snap, terms_version=version,
                status=Participant.Status.RESERVED,
            )
            created.append(str(participant.pk))
            current_count += 1
        except Exception as exc:
            errors.append({"creator_id": key, "error": str(exc)})
    if created and current_count >= capacity and campaign.status != Campaign.Status.FULL:
        campaign.status = Campaign.Status.FULL
        campaign.save(update_fields=["status", "updated_at"])
    record_event(actor=actor, action="campaign.bulk_invite", target=campaign, metadata={"requested": len(creator_ids), "created": len(created), "skipped": len(skipped)})
    return {"created": created, "skipped": skipped, "errors": errors}
