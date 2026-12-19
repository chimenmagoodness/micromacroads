import uuid
from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models


class LicensingRequest(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SENT = "sent", "Sent"
        NEGOTIATING = "negotiating", "Negotiating"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"
        EXPIRED = "expired", "Expired"
        CANCELLED = "cancelled", "Cancelled"

    class UsageType(models.TextChoices):
        ORGANIC = "organic_reposting", "Organic reposting"
        PAID_AD = "paid_advertising", "Paid advertising"
        CREATOR_AUTHORIZED_AD = "creator_authorized_ad", "Creator-authorized advertising"
        IP_TRANSFER = "ip_transfer", "Intellectual-property transfer"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    listing = models.ForeignKey("content_marketplace.ContentListing", on_delete=models.CASCADE, related_name="licensing_requests")
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, related_name="licensing_requests")
    brand = models.ForeignKey("brands.BrandProfile", on_delete=models.CASCADE, related_name="licensing_requests")
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="licensing_requests_made")
    usage_type = models.CharField(max_length=28, choices=UsageType.choices, default=UsageType.ORGANIC)
    platforms = models.JSONField(default=list, blank=True)
    territory = models.CharField(max_length=120, blank=True)
    duration_days = models.PositiveIntegerField(default=30)
    start_date = models.DateField(null=True, blank=True)
    expiry_date = models.DateField(null=True, blank=True)
    editing_permissions = models.TextField(blank=True)
    exclusivity = models.BooleanField(default=False)
    paid_advertising_permission = models.BooleanField(default=False)
    creator_authorized_ad_permission = models.BooleanField(default=False)
    organic_reposting_permission = models.BooleanField(default=False)
    renewal_terms = models.TextField(blank=True)
    takedown_conditions = models.TextField(blank=True)
    proposed_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"), validators=[MinValueValidator(Decimal("0"))])
    currency = models.CharField(max_length=3, default="NGN")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SENT, db_index=True)
    negotiation_history = models.JSONField(default=list, blank=True)
    payment_confirmed = models.BooleanField(default=False, help_text="Remains False until a real provider integration confirms payment (Part 3+)")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("brand", "status")), models.Index(fields=("creator", "status")), models.Index(fields=("listing", "status"))]

    def __str__(self):
        return f"License {self.id} {self.usage_type}"


class LicensingOffer(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request = models.ForeignKey(LicensingRequest, on_delete=models.CASCADE, related_name="offers")
    offered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    proposed_price = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0"))])
    currency = models.CharField(max_length=3, default="NGN")
    terms = models.JSONField(default=dict, blank=True)
    message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]


class LicensingAgreement(models.Model):
    """Immutable snapshot created on acceptance. A normal license is NOT a copyright transfer."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request = models.OneToOneField(LicensingRequest, on_delete=models.CASCADE, related_name="agreement")
    snapshot = models.JSONField(default=dict)
    accepted_by_brand = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="licensing_agreements_brand")
    accepted_by_creator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="licensing_agreements_creator")
    is_ip_transfer = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Agreement {self.id}"
