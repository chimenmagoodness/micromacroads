from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from apps.audit.services import record_event
from .models import ContentListing, ListingFavorite


def _creator_owns(actor, listing):
    return listing.creator.user_id == actor.pk


@transaction.atomic
def create_listing(*, creator_profile, actor, **data):
    if creator_profile.user_id != actor.pk:
        raise PermissionDenied("Creators manage only their own listings.")
    data.pop("creator", None); data.pop("status", None)
    listing = ContentListing.objects.create(creator=creator_profile, **data)
    if listing.rights_declaration:
        listing.rights_declared_at = timezone.now()
        listing.save(update_fields=["rights_declared_at", "updated_at"])
    record_event(actor=actor, action="listing.created", target=listing)
    return listing


@transaction.atomic
def update_listing(*, listing, actor, **data):
    if not _creator_owns(actor, listing):
        raise PermissionDenied("Creators manage only their own listings.")
    data.pop("creator", None); data.pop("status", None)
    for k, v in data.items():
        setattr(listing, k, v)
    if listing.rights_declaration and not listing.rights_declared_at:
        listing.rights_declared_at = timezone.now()
    listing.save()
    return listing


def submit_listing_for_review(*, listing, actor):
    if not _creator_owns(actor, listing):
        raise PermissionDenied("Creators manage only their own listings.")
    if not listing.rights_declaration.strip():
        raise ValidationError("You must declare that you hold rights to license this content before submitting for review. A declaration is required but is not definitive legal proof.")
    if listing.status not in (ContentListing.Status.DRAFT, ContentListing.Status.REJECTED, ContentListing.Status.UNAVAILABLE):
        raise ValidationError("Listing cannot be submitted for review in its current state.")
    listing.status = ContentListing.Status.PENDING_REVIEW
    listing.save(update_fields=["status", "updated_at"])
    record_event(actor=actor, action="listing.submitted_for_review", target=listing)
    return listing


def publish_listing(*, listing, actor):
    if not (actor.is_superuser or actor.role in ("admin", "staff")):
        raise PermissionDenied("Marketplace publication requires staff moderation checks.")
    if not listing.rights_declaration.strip():
        raise ValidationError("Rights declaration is required to publish.")
    listing.status = ContentListing.Status.PUBLISHED
    listing.is_available = True
    listing.save(update_fields=["status", "is_available", "updated_at"])
    record_event(actor=actor, action="listing.published", target=listing)
    return listing


def reject_listing(*, listing, actor, reason=""):
    if not (actor.is_superuser or actor.role in ("admin", "staff")):
        raise PermissionDenied("Staff only.")
    listing.status = ContentListing.Status.REJECTED
    listing.review_reason = reason
    listing.save(update_fields=["status", "review_reason", "updated_at"])
    record_event(actor=actor, action="listing.rejected", target=listing)
    return listing


def archive_listing(*, listing, actor):
    if not _creator_owns(actor, listing) and not (actor.is_superuser or actor.role in ("admin", "staff")):
        raise PermissionDenied("Only the owning creator or staff may archive a listing.")
    listing.status = ContentListing.Status.ARCHIVED
    listing.is_available = False
    listing.save(update_fields=["status", "is_available", "updated_at"])
    return listing


def toggle_favorite(*, listing, actor):
    fav, created = ListingFavorite.objects.get_or_create(brand_user=actor, listing=listing)
    if not created:
        fav.delete()
        return False
    return True
