import hashlib
import secrets
from datetime import timedelta
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from apps.audit.services import record_event
from .models import BrandInvitation, BrandMembership, BrandProfile
from .permissions import has_brand_permission, require_brand_permission


def ensure_owner_membership(brand, user):
    membership, _ = BrandMembership.objects.get_or_create(brand=brand, user=user, defaults={"role": BrandMembership.Role.OWNER, "status": BrandMembership.Status.ACTIVE})
    if membership.role != BrandMembership.Role.OWNER:
        membership.role = BrandMembership.Role.OWNER
        membership.status = BrandMembership.Status.ACTIVE
        membership.save(update_fields=["role", "status"])
    return membership


@transaction.atomic
def invite_member(*, brand, actor, email, role=BrandMembership.Role.MEMBER):
    if not (actor.is_superuser or actor.role == "admin"):
        require_brand_permission(actor, brand, "team")
    raw = secrets.token_urlsafe(32)
    invitation = BrandInvitation.objects.create(brand=brand, email=email.lower(), role=role, token_hash=hashlib.sha256(raw.encode()).hexdigest(), invited_by=actor, expires_at=timezone.now() + timedelta(days=7))
    record_event(actor=actor, action="brand.invited_member", target=invitation, metadata={"email": email, "role": role})
    return invitation, raw


@transaction.atomic
def accept_invitation(*, raw_token, user):
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    invitation = BrandInvitation.objects.filter(token_hash=token_hash, accepted_at__isnull=True).select_related("brand").first()
    if not invitation or invitation.expires_at < timezone.now():
        raise ValidationError("Invitation is invalid or expired.")
    if invitation.email.lower() != user.email.lower():
        raise PermissionDenied("This invitation was issued to a different email address.")
    membership, _ = BrandMembership.objects.get_or_create(brand=invitation.brand, user=user, defaults={"role": invitation.role, "status": BrandMembership.Status.ACTIVE})
    membership.status = BrandMembership.Status.ACTIVE
    membership.role = invitation.role
    membership.save(update_fields=["status", "role"])
    invitation.accepted_at = timezone.now()
    invitation.save(update_fields=["accepted_at"])
    if user.role != "brand":
        user.role = "brand"
        user.save(update_fields=["role"])
    record_event(actor=user, action="brand.invitation_accepted", target=invitation.brand)
    return membership
