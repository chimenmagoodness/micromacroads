import hashlib
import secrets
from datetime import timedelta
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from apps.audit.services import record_event
from apps.brands.models import BrandMembership
from apps.brands.permissions import require_brand_permission
from apps.campaigns.models import Campaign
from apps.campaigns.services import ensure_version, snapshot_campaign
from apps.deliverables.models import Deliverable
from .models import Participant, Reservation, WaitlistEntry


class CapacityFull(ValidationError):
    pass


def occupying_qs(campaign):
    return Reservation.objects.filter(campaign=campaign, status__in=list(Reservation.OCCUPYING))


def capacity_info(campaign):
    used = occupying_qs(campaign).count()
    held = Reservation.objects.filter(campaign=campaign, status__in=[Reservation.Status.ACTIVE, Reservation.Status.SUBMITTED, Reservation.Status.UNDER_REVIEW]).count()
    approved = Reservation.objects.filter(campaign=campaign, status=Reservation.Status.APPROVED).count()
    return {"used": used, "held": held, "approved": approved, "available": max(campaign.max_capacity - used, 0), "max_capacity": campaign.max_capacity}


def _create_deliverables(participant, campaign):
    templates = campaign.required_deliverables or []
    if not templates:
        templates = [{"title": "Campaign content", "type": "video", "platform": (campaign.platforms[0] if campaign.platforms else "")}]
    created = []
    for t in templates:
        if isinstance(t, str):
            t = {"title": t}
        due = t.get("due_date") or campaign.submission_deadline
        created.append(Deliverable.objects.create(
            participant=participant, campaign=campaign, creator=participant.creator,
            title=t.get("title") or "Deliverable", deliverable_type=t.get("type") or "video",
            description=t.get("description") or "", platform=t.get("platform") or (campaign.platforms[0] if campaign.platforms else ""),
            due_date=due if hasattr(due, "hour") else campaign.submission_deadline,
            instructions=t.get("instructions") or campaign.content_guidelines or "",
        ))
    return created


@transaction.atomic
def reserve_campaign(*, campaign, creator_profile, actor, idempotency_key=""):
    # Lock the campaign row: all capacity decisions happen inside this transaction.
    locked = Campaign.objects.select_for_update().get(pk=campaign.pk)
    if actor.suspended_at or not actor.is_active:
        raise PermissionDenied("Suspended accounts cannot reserve campaign places.")
    if creator_profile.user_id != actor.pk and not (actor.is_superuser or actor.role == "admin"):
        raise PermissionDenied("Creators can reserve only for themselves.")
    # Idempotency: same key returns the original reservation; an existing occupying
    # reservation for this creator+campaign is also returned (repeated clicks are safe).
    if idempotency_key:
        existing = Reservation.objects.filter(campaign=locked, creator=creator_profile, idempotency_key=idempotency_key).first()
        if existing:
            return existing
    existing = Reservation.objects.filter(campaign=locked, creator=creator_profile, status__in=list(Reservation.OCCUPYING)).first()
    if existing:
        return existing
    if locked.status == Campaign.Status.FULL:
        raise CapacityFull("Campaign capacity is full. No place was reserved; join the waitlist instead.")
    if locked.status != Campaign.Status.PUBLISHED:
        raise ValidationError(f"Campaign is not open for reservations (status={locked.status}).")
    now = timezone.now()
    if locked.application_opens and now < locked.application_opens:
        raise ValidationError("Application window has not opened.")
    if locked.application_closes and now > locked.application_closes:
        raise ValidationError("Application window has closed.")
    used = occupying_qs(locked).count()
    if used >= locked.max_capacity:
        raise CapacityFull("Campaign capacity is full. No place was reserved; join the waitlist instead.")
    version = ensure_version(locked, actor)
    snap = snapshot_campaign(locked)
    eligibility = {"creator_id": str(creator_profile.pk), "categories": creator_profile.categories, "platforms": creator_profile.platforms, "checked_at": now.isoformat()}
    expires = now + timedelta(hours=locked.reservation_hold_hours or 48)
    reservation = Reservation.objects.create(
        campaign=locked, creator=creator_profile, status=Reservation.Status.ACTIVE,
        expires_at=expires, terms_version=version, terms_snapshot=snap, eligibility_snapshot=eligibility,
        idempotency_key=(idempotency_key or "")[:120],
    )
    participant = Participant.objects.create(
        campaign=locked, creator=creator_profile, reservation=reservation,
        terms_snapshot=snap, terms_version=version, submission_deadline_snapshot=locked.submission_deadline,
    )
    _create_deliverables(participant, locked)
    if occupying_qs(locked).count() >= locked.max_capacity:
        locked.status = Campaign.Status.FULL
        locked.save(update_fields=["status", "updated_at"])
    record_event(actor=actor, action="reservation.created", target=reservation, metadata={"campaign_id": str(locked.pk), "expires_at": expires.isoformat()})
    from apps.notifications.services import notify
    try:
        notify(recipient=actor, title="Campaign place held", body=f"Your place in '{locked.title}' is held until {expires.isoformat()}. Complete the next step before it expires.", notification_type="reservation", related=reservation)
    except Exception:
        pass
    return reservation


@transaction.atomic
def approve_reservation(*, reservation, actor):
    require_brand_permission(actor, reservation.campaign.brand, "review") if not (actor.is_superuser or actor.role == "admin") else None
    locked = Reservation.objects.select_for_update().get(pk=reservation.pk)
    if locked.status not in (Reservation.Status.ACTIVE, Reservation.Status.SUBMITTED, Reservation.Status.UNDER_REVIEW):
        raise ValidationError("Only an active/submitted reservation can be approved.")
    locked.status = Reservation.Status.APPROVED
    locked.expires_at = None
    locked.save(update_fields=["status", "expires_at", "updated_at"])
    if hasattr(locked, "participant"):
        locked.participant.status = Participant.Status.IN_PROGRESS
        locked.participant.save(update_fields=["status", "updated_at"])
    record_event(actor=actor, action="reservation.approved", target=locked)
    from apps.notifications.services import notify
    notify(recipient=locked.creator.user, title="Reservation approved", body=f"Your place in '{locked.campaign.title}' is approved and permanently occupies your spot.", notification_type="reservation", related=locked)
    return locked


@transaction.atomic
def reject_reservation(*, reservation, actor, reason=""):
    if not (actor.is_superuser or actor.role == "admin"):
        require_brand_permission(actor, reservation.campaign.brand, "review")
    locked = Reservation.objects.select_for_update().get(pk=reservation.pk)
    if locked.status == Reservation.Status.APPROVED:
        raise ValidationError("An approved reservation permanently occupies its place and cannot be rejected through this path; open a dispute.")
    if locked.status not in (Reservation.Status.ACTIVE, Reservation.Status.SUBMITTED, Reservation.Status.UNDER_REVIEW):
        raise ValidationError("Reservation is not in a rejectable state.")
    locked.status = Reservation.Status.REJECTED
    locked.release_reason = (reason or "Rejected by brand")[:240]
    locked.save(update_fields=["status", "release_reason", "updated_at"])
    _after_release(locked)
    record_event(actor=actor, action="reservation.rejected", target=locked, metadata={"reason": locked.release_reason})
    return locked


def _after_release(reservation):
    if hasattr(reservation, "participant"):
        reservation.participant.status = Participant.Status.WITHDRAWN
        reservation.participant.save(update_fields=["status", "updated_at"])
    campaign = reservation.campaign
    if campaign.status == Campaign.Status.FULL and capacity_info(campaign)["available"] > 0:
        campaign.status = Campaign.Status.PUBLISHED
        campaign.save(update_fields=["status", "updated_at"])


@transaction.atomic
def withdraw_reservation(*, reservation, actor, reason=""):
    if reservation.creator.user_id != actor.pk and not (actor.is_superuser or actor.role == "admin"):
        raise PermissionDenied("Creators can withdraw only their own reservations.")
    locked = Reservation.objects.select_for_update().get(pk=reservation.pk)
    if locked.status == Reservation.Status.APPROVED:
        raise ValidationError("An approved reservation permanently occupies its place. Withdrawal after approval requires a dispute/support process and does not reopen the place automatically.")
    if locked.status not in (Reservation.Status.ACTIVE, Reservation.Status.SUBMITTED, Reservation.Status.UNDER_REVIEW):
        raise ValidationError("Reservation cannot be withdrawn in its current state.")
    locked.status = Reservation.Status.WITHDRAWN
    locked.release_reason = (reason or "Withdrawn by creator")[:240]
    locked.save(update_fields=["status", "release_reason", "updated_at"])
    _after_release(locked)
    record_event(actor=actor, action="reservation.withdrawn", target=locked)
    return locked


@transaction.atomic
def cancel_reservation_brand(*, reservation, actor, reason=""):
    if not (actor.is_superuser or actor.role == "admin"):
        require_brand_permission(actor, reservation.campaign.brand, "campaigns")
    locked = Reservation.objects.select_for_update().get(pk=reservation.pk)
    if locked.status == Reservation.Status.APPROVED:
        raise ValidationError("Approved places are not released by cancellation.")
    if locked.status not in (Reservation.Status.ACTIVE, Reservation.Status.SUBMITTED, Reservation.Status.UNDER_REVIEW):
        raise ValidationError("Reservation cannot be cancelled in its current state.")
    locked.status = Reservation.Status.CANCELLED
    locked.release_reason = (reason or "Cancelled by brand")[:240]
    locked.save(update_fields=["status", "release_reason", "updated_at"])
    _after_release(locked)
    record_event(actor=actor, action="reservation.cancelled", target=locked)
    return locked


def expire_reservations(now=None):
    now = now or timezone.now()
    expired_ids = list(Reservation.objects.filter(status=Reservation.Status.ACTIVE, expires_at__isnull=False, expires_at__lt=now).values_list("pk", flat=True))
    count = 0
    for rid in expired_ids:
        with transaction.atomic():
            r = Reservation.objects.select_for_update().get(pk=rid)
            if r.status != Reservation.Status.ACTIVE:
                continue
            r.status = Reservation.Status.EXPIRED
            r.release_reason = "Temporary hold expired"
            r.save(update_fields=["status", "release_reason", "updated_at"])
            _after_release(r)
            record_event(actor=None, action="reservation.expired", target=r)
            count += 1
    return count


@transaction.atomic
def join_waitlist(*, campaign, creator_profile, actor):
    if creator_profile.user_id != actor.pk:
        raise PermissionDenied("You can join the waitlist only for yourself.")
    entry, _ = WaitlistEntry.objects.get_or_create(campaign=campaign, creator=creator_profile, status="waiting", defaults={"position": WaitlistEntry.objects.filter(campaign=campaign, status="waiting").count() + 1})
    return entry
