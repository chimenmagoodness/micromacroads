import uuid
from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models


class Invoice(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ISSUED = "issued", "Issued"
        PARTIALLY_PAID = "partially_paid", "Partially paid"
        PAID = "paid", "Paid"
        OVERDUE = "overdue", "Overdue"
        VOID = "void", "Void"
        CANCELLED = "cancelled", "Cancelled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    brand = models.ForeignKey("brands.BrandProfile", on_delete=models.CASCADE, related_name="invoices")
    client_name = models.CharField(max_length=200, blank=True)
    contact = models.ForeignKey("crm.Contact", on_delete=models.SET_NULL, null=True, blank=True, related_name="invoices")
    lead = models.ForeignKey("crm.Lead", on_delete=models.SET_NULL, null=True, blank=True, related_name="invoices")
    invoice_number = models.CharField(max_length=40, unique=True, blank=True, editable=False)
    issue_date = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True, db_index=True)
    currency = models.CharField(max_length=3, default="NGN")
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"), validators=[MinValueValidator(Decimal("0"))])
    tax_rate = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("0"))
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT, db_index=True)
    notes = models.TextField(blank=True)
    terms = models.TextField(blank=True)
    proposal = models.ForeignKey("proposals.Proposal", on_delete=models.SET_NULL, null=True, blank=True, related_name="invoices")
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.SET_NULL, null=True, blank=True, related_name="invoices")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("brand", "status")), models.Index(fields=("status", "due_date"))]

    def save(self, *a, **kw):
        if not self.invoice_number:
            self.invoice_number = f"INV-{str(self.id).replace('-', '')[:10].upper()}"
        super().save(*a, **kw)

    @property
    def subtotal(self):
        return sum((li.amount for li in self.line_items.all()), Decimal("0.00"))

    @property
    def tax_amount(self):
        base = max(self.subtotal - (self.discount or Decimal("0")), Decimal("0.00"))
        return (base * (self.tax_rate or Decimal("0")) / Decimal("100")).quantize(Decimal("0.01"))

    @property
    def total(self):
        base = max(self.subtotal - (self.discount or Decimal("0")), Decimal("0.00"))
        return (base + self.tax_amount).quantize(Decimal("0.01"))

    @property
    def amount_paid(self):
        return sum((p.amount for p in self.manual_payments.all()), Decimal("0.00"))

    @property
    def outstanding_balance(self):
        return max(self.total - self.amount_paid, Decimal("0.00"))

    def __str__(self):
        return self.invoice_number


class InvoiceLineItem(models.Model):
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="line_items")
    description = models.CharField(max_length=240)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("1"), validators=[MinValueValidator(Decimal("0"))])
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"), validators=[MinValueValidator(Decimal("0"))])
    currency = models.CharField(max_length=3, blank=True)

    @property
    def amount(self):
        return (self.quantity * self.unit_price).quantize(Decimal("0.01"))


class ManualPaymentRecord(models.Model):
    """Manually recorded payment. NEVER provider-confirmed unless a real integration says so."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="manual_payments")
    amount = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    currency = models.CharField(max_length=3, default="NGN")
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="manual_payment_records")
    recorded_at = models.DateTimeField(auto_now_add=True)
    reference = models.CharField(max_length=120, blank=True)
    note = models.TextField(blank=True)
    is_provider_confirmed = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ["-recorded_at"]


class InvoiceReminder(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="reminders")
    reminder_type = models.CharField(max_length=40, default="due")
    # Idempotency key: one reminder per invoice/type/period-window enforced in service
    idempotency_key = models.CharField(max_length=120, unique=True, db_index=True)
    sent_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        ordering = ["-sent_at"]
