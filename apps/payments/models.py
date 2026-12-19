import uuid
from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models


class PaymentTransaction(models.Model):
    """One provider transaction attempt. Status reflects provider-confirmed state only."""

    class Status(models.TextChoices):
        INITIATED = "initiated", "Initiated"
        PENDING = "pending", "Pending"
        SUCCESS = "success", "Success"
        FAILED = "failed", "Failed"
        REFUNDED = "refunded", "Refunded"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.CASCADE, null=True, blank=True, related_name="transactions")
    invoice = models.ForeignKey("invoices.Invoice", on_delete=models.CASCADE, null=True, blank=True, related_name="transactions")
    licensing_request = models.ForeignKey("licensing.LicensingRequest", on_delete=models.CASCADE, null=True, blank=True, related_name="transactions")
    reference = models.CharField(max_length=120, unique=True, db_index=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.INITIATED, db_index=True)
    provider_reference = models.CharField(max_length=120, blank=True, db_index=True)
    provider_response = models.JSONField(default=dict, blank=True)
    webhook_idempotency_key = models.CharField(max_length=120, blank=True, db_index=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("status", "created_at"))]

    def __str__(self):
        return f"{self.reference} {self.amount} {self.currency} {self.status}"


class Payout(models.Model):
    class Status(models.TextChoices):
        REQUESTED = "requested", "Requested"
        APPROVED = "approved", "Approved"
        PAID = "paid", "Paid"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, related_name="payouts")
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.CASCADE, null=True, blank=True, related_name="payouts")
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.REQUESTED, db_index=True)
    provider_reference = models.CharField(max_length=120, blank=True, db_index=True)
    provider_response = models.JSONField(default=dict, blank=True)
    requested_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-requested_at"]
        indexes = [models.Index(fields=("creator", "status"))]

    def __str__(self):
        return f"Payout {self.amount} {self.currency} {self.status}"


class ProviderConfiguration(models.Model):
    """Payment provider configuration. Credentials are expected in environment
    variables; this record stores non-secret configuration and capability state."""

    class Provider(models.TextChoices):
        PAYSTACK = "paystack", "Paystack"
        MOCK = "mock", "Mock (test/local only)"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    provider = models.CharField(max_length=20, choices=Provider.choices, unique=True)
    name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=False)
    test_mode = models.BooleanField(default=True)
    supported_currencies = models.JSONField(default=list, blank=True, help_text="ISO currency codes this provider is configured for.")
    capabilities = models.JSONField(default=dict, blank=True, help_text="Normalized capability flags from the provider adapter.")
    documentation_url = models.URLField(blank=True)
    date_checked = models.CharField(max_length=10, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["provider"]

    def __str__(self):
        return f"{self.provider} ({'active' if self.is_active else 'inactive'})"


class ProviderEvent(models.Model):
    """Immutable record of a provider webhook/event. Payload is redacted (no raw
    cards, credentials or unnecessary personal data). Used for idempotency and
    reconciliation."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    provider = models.CharField(max_length=20, db_index=True)
    event_id = models.CharField(max_length=120, db_index=True, help_text="Provider event id; enforced unique per provider.")
    event_type = models.CharField(max_length=80, db_index=True)
    status = models.CharField(max_length=20, default="received", db_index=True)  # received / processed / failed / ignored
    payload = models.JSONField(default=dict, blank=True, help_text="Redacted event payload.")
    received_at = models.DateTimeField(auto_now_add=True, db_index=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-received_at"]
        constraints = [
            models.UniqueConstraint(fields=["provider", "event_id"], name="unique_provider_event_id"),
        ]
        indexes = [models.Index(fields=["provider", "status", "received_at"])]

    def __str__(self):
        return f"{self.provider} {self.event_type} {self.event_id}"


class PlatformFeeRule(models.Model):
    """Versioned, auditable fee rules. Never retroactively applied to completed
    transactions; each transaction stores its own FeeCalculationSnapshot."""

    class FeeType(models.TextChoices):
        PLATFORM_FEE = "platform_fee", "Platform fee"
        PROCESSING_FEE = "processing_fee", "Payment processing fee"
        TAX = "tax", "Tax"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    campaign_type = models.CharField(max_length=24, blank=True, help_text="Campaign type this rule applies to (empty = all).")
    fee_type = models.CharField(max_length=20, choices=FeeType.choices)
    rate = models.DecimalField(max_digits=6, decimal_places=4, help_text="Fee rate as a fraction, e.g. 0.05 = 5%.")
    min_amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"))
    max_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=3, default="NGN")
    effective_from = models.DateField(auto_now_add=True)
    effective_to = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    version = models.PositiveIntegerField(default=1)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["-effective_from", "fee_type"]
        indexes = [models.Index(fields=["fee_type", "currency", "is_active"])]

    def __str__(self):
        return f"{self.fee_type} {self.rate} {self.currency} v{self.version}"


class FeeCalculationSnapshot(models.Model):
    """Immutable snapshot of fees used at transaction time."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.CASCADE, null=True, blank=True, related_name="fee_snapshots")
    payment_transaction = models.ForeignKey(PaymentTransaction, on_delete=models.CASCADE, null=True, blank=True, related_name="fee_snapshots")
    payout = models.ForeignKey(Payout, on_delete=models.CASCADE, null=True, blank=True, related_name="fee_snapshots")
    fee_type = models.CharField(max_length=20, choices=PlatformFeeRule.FeeType.choices)
    base_amount = models.DecimalField(max_digits=14, decimal_places=2)
    rate = models.DecimalField(max_digits=6, decimal_places=4)
    fee_amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=3)
    rule_version = models.PositiveIntegerField()
    calculated_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-calculated_at"]

    def __str__(self):
        return f"{self.fee_type} {self.fee_amount} {self.currency}"


class CampaignFunding(models.Model):
    """Server-calculated campaign funding requirement and confirmation state.

    Funding requirement is derived from accepted campaign terms (capacity × reward
    + fees + tax). It is NOT derived from browser-supplied values. A campaign must
    not be treated as funded until confirmed payments cover total_required.
    """

    class Status(models.TextChoices):
        UNFUNDED = "unfunded", "Unfunded"
        PARTIAL = "partial", "Partially funded"
        FULL = "full", "Fully funded"
        OVERFUNDED = "overfunded", "Overfunded"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    campaign = models.OneToOneField("campaigns.Campaign", on_delete=models.CASCADE, related_name="funding")
    currency = models.CharField(max_length=3, default="NGN")
    creator_reward_total = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"))
    platform_fee_total = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"))
    processing_fee_total = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"))
    tax_total = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"))
    total_required = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"))
    total_confirmed = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"))
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.UNFUNDED, db_index=True)
    funding_locked = models.BooleanField(default=False, help_text="When locked, no further funding changes are permitted.")
    funding_confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["campaign", "status"])]

    def __str__(self):
        return f"Funding {self.campaign.public_reference} {self.total_confirmed}/{self.total_required} {self.currency}"

    @property
    def outstanding(self):
        return max(self.total_required - self.total_confirmed, Decimal("0"))

    @property
    def is_fully_funded(self):
        return self.status == self.Status.FULL and self.total_confirmed >= self.total_required


class CreatorEarnings(models.Model):
    """Server-calculated creator reward entitlement for one campaign participation.

    Rewards become payable only after the established verification/qualification
    review workflow is satisfied; calculation uses accepted campaign terms, never
    browser-supplied values.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        UNDER_REVIEW = "under_review", "Under review"
        APPROVED = "approved", "Approved (payable)"
        PAID = "paid", "Paid"
        REVERSED = "reversed", "Reversed"
        ADJUSTED = "adjusted", "Adjusted"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, related_name="earnings")
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.CASCADE, related_name="creator_earnings")
    participant = models.ForeignKey("reservations.Participant", on_delete=models.CASCADE, related_name="earnings")
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    currency = models.CharField(max_length=3, default="NGN")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    reward_calculation_snapshot = models.JSONField(default=dict, blank=True, help_text="Accepted terms + fee snapshot used for calculation.")
    qualification_met = models.BooleanField(default=False)
    qualification_note = models.TextField(blank=True)
    reason_code = models.CharField(max_length=40, blank=True)
    idempotency_key = models.CharField(max_length=120, blank=True, db_index=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["idempotency_key"], name="unique_creator_earnings_idempotency_key",
                                    condition=models.Q(idempotency_key__isnull=False) & ~models.Q(idempotency_key="")),
        ]
        indexes = [models.Index(fields=["creator", "status"]), models.Index(fields=["campaign", "status"])]

    def __str__(self):
        return f"Earnings {self.creator_id} {self.amount} {self.currency} [{self.status}]"


class Refund(models.Model):
    """Refund of a provider-confirmed payment. Cumulative refunds cannot exceed
    the refundable (paid) amount of the original transaction."""

    class Status(models.TextChoices):
        REQUESTED = "requested", "Requested"
        APPROVED = "approved", "Approved"
        PROCESSED = "processed", "Processed"
        FAILED = "failed", "Failed"
        REVERSED = "reversed", "Reversed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    payment_transaction = models.ForeignKey(PaymentTransaction, on_delete=models.CASCADE, related_name="refunds")
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.REQUESTED, db_index=True)
    provider_reference = models.CharField(max_length=120, blank=True, db_index=True)
    provider_response = models.JSONField(default=dict, blank=True)
    reason = models.TextField(blank=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="refunds_requested")
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="refunds_approved")
    processed_at = models.DateTimeField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=120, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["idempotency_key"], name="unique_refund_idempotency_key",
                                    condition=models.Q(idempotency_key__isnull=False) & ~models.Q(idempotency_key="")),
        ]
        indexes = [models.Index(fields=["payment_transaction", "status"]), models.Index(fields=["status", "created_at"])]

    @property
    def refundable_amount(self):
        paid = self.payment_transaction.amount if self.payment_transaction.status == PaymentTransaction.Status.SUCCESS else Decimal("0")
        already = sum((r.amount for r in self.payment_transaction.refunds.exclude(pk=self.pk).filter(status__in=["approved", "processed"])), Decimal("0"))
        return max(paid - already, Decimal("0"))

    def __str__(self):
        return f"Refund {self.payment_transaction.reference} {self.amount} {self.currency} [{self.status}]"


class ReconciliationBatch(models.Model):
    """A reconciliation run comparing provider-reported events with internal
    payment transactions and ledger postings."""

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        COMPLETED = "completed", "Completed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN, db_index=True)
    date_from = models.DateField(null=True, blank=True)
    date_to = models.DateField(null=True, blank=True)
    provider = models.CharField(max_length=20, default="paystack")
    total_provider_events = models.PositiveIntegerField(default=0)
    total_internal_transactions = models.PositiveIntegerField(default=0)
    matched = models.PositiveIntegerField(default=0)
    mismatched = models.PositiveIntegerField(default=0)
    missing_internal = models.PositiveIntegerField(default=0)
    missing_provider = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "created_at"])]

    def __str__(self):
        return f"Reconciliation {self.pk} [{self.status}]"


class ReconciliationItem(models.Model):
    class ItemStatus(models.TextChoices):
        MATCHED = "matched", "Matched"
        MISMATCHED = "mismatched", "Mismatched"
        MISSING_INTERNAL = "missing_internal", "Missing internal record"
        MISSING_PROVIDER = "missing_provider", "Missing provider record"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    batch = models.ForeignKey(ReconciliationBatch, on_delete=models.CASCADE, related_name="items")
    provider_event = models.ForeignKey(ProviderEvent, on_delete=models.CASCADE, null=True, blank=True, related_name="reconciliation_items")
    payment_transaction = models.ForeignKey(PaymentTransaction, on_delete=models.CASCADE, null=True, blank=True, related_name="reconciliation_items")
    provider_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    internal_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=3, blank=True)
    status = models.CharField(max_length=24, choices=ItemStatus.choices, db_index=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=["batch", "status"])]

    def __str__(self):
        return f"ReconItem {self.status}"





