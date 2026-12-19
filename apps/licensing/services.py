from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from apps.audit.services import record_event
from apps.brands.permissions import require_brand_permission
from apps.notifications.services import notify
from .models import LicensingAgreement, LicensingOffer, LicensingRequest


def _snapshot(req):
    return {
        "listing_id": str(req.listing_id), "creator_id": str(req.creator_id), "brand_id": str(req.brand_id),
        "usage_type": req.usage_type, "platforms": req.platforms, "territory": req.territory,
        "duration_days": req.duration_days, "start_date": str(req.start_date or ""), "expiry_date": str(req.expiry_date or ""),
        "editing_permissions": req.editing_permissions, "exclusivity": req.exclusivity,
        "paid_advertising_permission": req.paid_advertising_permission,
        "creator_authorized_ad_permission": req.creator_authorized_ad_permission,
        "organic_reposting_permission": req.organic_reposting_permission,
        "renewal_terms": req.renewal_terms, "takedown_conditions": req.takedown_conditions,
        "price": str(req.proposed_price), "currency": req.currency,
        "is_ip_transfer": req.usage_type == LicensingRequest.UsageType.IP_TRANSFER,
        "note": "A normal license is not a copyright transfer." if req.usage_type != LicensingRequest.UsageType.IP_TRANSFER else "Intellectual-property transfer as specified.",
    }


@transaction.atomic
def create_request(*, listing, brand, actor, **data):
    if not (actor.is_superuser or actor.role == "admin"):
        require_brand_permission(actor, brand, "campaigns")
    if listing.status != "published" and not listing.is_available:
        raise ValidationError("Listing is not available for licensing.")
    data.pop("creator", None); data.pop("brand", None); data.pop("listing", None); data.pop("status", None); data.pop("payment_confirmed", None)
    req = LicensingRequest.objects.create(listing=listing, creator=listing.creator, brand=brand, requested_by=actor, **data)
    req.negotiation_history = [{"event": "request_sent", "by": str(actor.pk), "at": timezone.now().isoformat(), "price": str(req.proposed_price), "currency": req.currency}]
    req.save(update_fields=["negotiation_history", "updated_at"])
    record_event(actor=actor, action="licensing.requested", target=req)
    notify(recipient=listing.creator.user, title="Licensing request received", body=f"A brand requested licensing for '{listing.title}'.", notification_type="licensing", related=req)
    return req


def _is_party(actor, req):
    if actor.pk == req.creator.user_id:
        return "creator"
    if actor.is_superuser or actor.role == "admin":
        return "staff"
    from apps.brands.permissions import has_brand_permission
    if has_brand_permission(actor, req.brand, "campaigns"):
        return "brand"
    return None


@transaction.atomic
def make_offer(*, request_obj, actor, proposed_price, currency=None, terms=None, message=""):
    party = _is_party(actor, request_obj)
    if not party:
        raise PermissionDenied("Only the creator or an authorized brand member may negotiate.")
    if request_obj.status in (LicensingRequest.Status.ACCEPTED, LicensingRequest.Status.REJECTED, LicensingRequest.Status.CANCELLED, LicensingRequest.Status.EXPIRED):
        raise ValidationError("This licensing request is closed.")
    offer = LicensingOffer.objects.create(request=request_obj, offered_by=actor, proposed_price=proposed_price, currency=currency or request_obj.currency, terms=terms or {}, message=message)
    request_obj.proposed_price = proposed_price
    if currency:
        request_obj.currency = currency
    request_obj.status = LicensingRequest.Status.NEGOTIATING
    request_obj.negotiation_history = list(request_obj.negotiation_history or []) + [{"event": "offer", "by": str(actor.pk), "party": party, "price": str(proposed_price), "currency": offer.currency, "at": timezone.now().isoformat()}]
    request_obj.save(update_fields=["proposed_price", "currency", "status", "negotiation_history", "updated_at"])
    record_event(actor=actor, action="licensing.offer", target=request_obj, metadata={"price": str(proposed_price)})
    other = request_obj.creator.user if party == "brand" else actor
    return offer


@transaction.atomic
def accept_request(*, request_obj, actor):
    party = _is_party(actor, request_obj)
    if not party:
        raise PermissionDenied("Only a party to this license may accept.")
    if request_obj.status in (LicensingRequest.Status.ACCEPTED, LicensingRequest.Status.REJECTED, LicensingRequest.Status.CANCELLED):
        raise ValidationError("This request is already closed.")
    # Both brand and creator sides must be represented over the negotiation:
    # accepting creates the immutable agreement snapshot. Payment remains unconfirmed.
    request_obj.status = LicensingRequest.Status.ACCEPTED
    request_obj.negotiation_history = list(request_obj.negotiation_history or []) + [{"event": "accepted", "by": str(actor.pk), "party": party, "at": timezone.now().isoformat()}]
    request_obj.save(update_fields=["status", "negotiation_history", "updated_at"])
    agreement = LicensingAgreement.objects.create(
        request=request_obj, snapshot=_snapshot(request_obj),
        accepted_by_brand=actor if party == "brand" else None,
        accepted_by_creator=actor if party in ("creator",) else None,
        is_ip_transfer=request_obj.usage_type == LicensingRequest.UsageType.IP_TRANSFER,
    )
    if request_obj.listing.status == "published":
        request_obj.listing.status = "licensed"
        request_obj.listing.save(update_fields=["status", "updated_at"])
    record_event(actor=actor, action="licensing.accepted", target=request_obj, metadata={"agreement_id": str(agreement.pk), "payment_confirmed": False})
    return agreement


@transaction.atomic
def reject_request(*, request_obj, actor, reason=""):
    if not _is_party(actor, request_obj):
        raise PermissionDenied("Only a party may reject.")
    request_obj.status = LicensingRequest.Status.REJECTED
    request_obj.negotiation_history = list(request_obj.negotiation_history or []) + [{"event": "rejected", "by": str(actor.pk), "reason": reason, "at": timezone.now().isoformat()}]
    request_obj.save(update_fields=["status", "negotiation_history", "updated_at"])
    record_event(actor=actor, action="licensing.rejected", target=request_obj)
    return request_obj
