import uuid
from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone


class Proposal(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SENT = "sent", "Sent"
        VIEWED = "viewed", "Viewed"
        REVISION_REQUESTED = "revision_requested", "Revision requested"
        ACCEPTED = "accepted", "Accepted"
        DECLINED = "declined", "Declined"
        EXPIRED = "expired", "Expired"
        CANCELLED = "cancelled", "Cancelled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    brand = models.ForeignKey("brands.BrandProfile", on_delete=models.CASCADE, related_name="proposals")
    lead = models.ForeignKey("crm.Lead", on_delete=models.SET_NULL, null=True, blank=True, related_name="proposals")
    contact = models.ForeignKey("crm.Contact", on_delete=models.SET_NULL, null=True, blank=True, related_name="proposals")
    reference = models.CharField(max_length=40, unique=True, blank=True, editable=False)
    title = models.CharField(max_length=200)
    objectives = models.TextField(blank=True)
    strategy = models.TextField(blank=True)
    creator_quantity = models.PositiveIntegerField(default=1)
    deliverables_summary = models.TextField(blank=True)
    platforms = models.JSONField(default=list, blank=True)
    duration = models.CharField(max_length=100, blank=True)
    currency = models.CharField(max_length=3, default="NGN")
    tax_rate = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("0"))
    terms = models.TextField(blank=True)
    valid_until = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.DRAFT, db_index=True)
    preparer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="proposals_prepared")
    converted_campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.SET_NULL, null=True, blank=True, related_name="source_proposals")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("brand", "status")), models.Index(fields=("status", "valid_until"))]

    def save(self, *a, **kw):
        if not self.reference:
            self.reference = f"PRP-{str(self.id).replace('-', '')[:10].upper()}"
        super().save(*a, **kw)

    @property
    def subtotal(self):
        return sum((li.amount for li in self.line_items.all()), Decimal("0"))

    @property
    def total(self):
        return self.subtotal * (Decimal("1") + (self.tax_rate or Decimal("0")) / Decimal("100"))

    def __str__(self):
        return self.title


class ProposalLineItem(models.Model):
    proposal = models.ForeignKey(Proposal, on_delete=models.CASCADE, related_name="line_items")
    description = models.CharField(max_length=240)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("1"), validators=[MinValueValidator(Decimal("0"))])
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"), validators=[MinValueValidator(Decimal("0"))])

    @property
    def amount(self):
        return (self.quantity * self.unit_price).quantize(Decimal("0.01"))


class ProposalRevision(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    proposal = models.ForeignKey(Proposal, on_delete=models.CASCADE, related_name="revisions")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    snapshot = models.JSONField(default=dict)
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
