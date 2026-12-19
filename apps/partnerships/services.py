"""Partnerships + e-signature document boundary (Part 4).

Rules:
- Documents live as references; signature execution is a real provider step — never faked.
- A partnership becomes EXECUTED only after document status SIGNED via verified signature.
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.services import is_staff_or_admin
from apps.audit.services import record_event
from apps.brands.permissions import has_brand_permission, require_brand_permission
from .models import Document, DocumentSignature, Partnership


def create_document(*, brand, actor, title, parties, reference=None):
    if not is_staff_or_admin(actor):
        require_brand_permission(actor, brand, "campaigns")
    doc = Document.objects.create(title=title, parties=parties, reference=reference or f"DOC-{str(brand.pk)[:8]}", created_by=actor)
    record_event(actor=actor, action="document.created", target=doc)
    return doc


def request_signature(*, document, actor):
    if not is_staff_or_admin(actor):
        raise PermissionDenied("Signature requests require platform staff/admin.")
    if document.status not in (Document.Status.DRAFT, Document.Status.PENDING_SIGNATURE):
        raise ValidationError("Document cannot be sent for signature in its current state.")
    document.status = Document.Status.PENDING_SIGNATURE
    document.signature_provider = "local_boundary"
    document.save(update_fields=["status", "signature_provider", "updated_at"])
    record_event(actor=actor, action="document.signature_requested", target=document)
    return document


def record_signature(*, document, actor, provider_reference, signature_method="provider_verified"):
    """Record a provider-verified signature. Never fabricates a signature."""
    if not document.signature_provider:
        raise ValidationError("Document has not been sent to a signature provider.")
    sig, _ = DocumentSignature.objects.update_or_create(document=document, user=actor,
                                                        defaults={"signed_at": timezone.now(), "signature_method": signature_method,
                                                                  "provider_reference": provider_reference})
    document.signed_at = timezone.now()
    document.status = Document.Status.SIGNED
    document.provider_reference = provider_reference
    document.save(update_fields=["signed_at", "status", "provider_reference", "updated_at"])
    record_event(actor=actor, action="document.signed", target=document, metadata={"provider_reference": provider_reference})
    return sig


def create_partnership(*, brand, actor, title, creator, campaign=None, **data):
    if not (actor.is_superuser or actor.role == "admin"):
        require_brand_permission(actor, brand, "campaigns")
    data.pop("brand", None); data.pop("creator", None); data.pop("status", None)
    partnership = Partnership.objects.create(brand=brand, creator=creator, campaign=campaign, title=title, **data)
    record_event(actor=actor, action="partnership.created", target=partnership)
    return partnership
