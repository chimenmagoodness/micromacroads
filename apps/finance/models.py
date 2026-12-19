import uuid
from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Sum
from django.utils import timezone


class LedgerAccount(models.Model):
    """Chart of accounts. Every account carries an explicit currency and a normal-balance side."""

    class Type(models.TextChoices):
        ASSET = "asset", "Asset"
        LIABILITY = "liability", "Liability"
        EQUITY = "equity", "Equity"
        REVENUE = "revenue", "Revenue"
        EXPENSE = "expense", "Expense"

    class NormalSide(models.TextChoices):
        DEBIT = "debit", "Debit"
        CREDIT = "credit", "Credit"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=160)
    type = models.CharField(max_length=16, choices=Type.choices)
    normal_side = models.CharField(max_length=6, choices=NormalSide.choices, default=NormalSide.DEBIT)
    code = models.CharField(max_length=40, unique=True, db_index=True)
    currency = models.CharField(max_length=3, default="NGN", help_text="Accounting currency of this account.")
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.code} {self.name} ({self.currency})"


class LedgerEntry(models.Model):
    """One posting line of a double-entry journal transaction.

    Posted entries are immutable; corrections use compensating reversal entries.
    Each entry_group (journal) must balance: sum(debits) == sum(credits) per currency.
    """

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        POSTED = "posted", "Posted"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    entry_group = models.CharField(max_length=120, db_index=True, help_text="Journal id shared by the paired debit/credit rows.")
    account = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT, related_name="entries")
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    currency = models.CharField(max_length=3, default="NGN")
    is_debit = models.BooleanField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.POSTED, db_index=True)
    idempotency_key = models.CharField(max_length=120, blank=True, db_index=True, help_text="Prevents duplicate postings from retries/webhooks.")
    reversal_of = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True, related_name="reversals", help_text="The entry this posting reverses.")
    description = models.TextField(blank=True)
    reference_type = models.CharField(max_length=60, blank=True)
    reference_id = models.CharField(max_length=64, blank=True, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    posted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["account", "created_at"], name="finance_led_account_8445ca_idx"),
            models.Index(fields=["entry_group"], name="finance_led_entry_g_16f28e_idx"),
            models.Index(fields=["idempotency_key"], name="finance_led_idem_idx"),
            models.Index(fields=["entry_group", "currency"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["idempotency_key"],
                name="unique_ledger_entry_idempotency_key",
                condition=models.Q(idempotency_key__isnull=False) & ~models.Q(idempotency_key=""),
            ),
        ]

    def __str__(self):
        return f"{'DR' if self.is_debit else 'CR'} {self.account.code} {self.amount} {self.currency} [{self.status}]"

    def save(self, *args, **kwargs):
        if self.pk:
            existing = LedgerEntry.objects.filter(pk=self.pk).first()
            if existing and existing.status == existing.Status.POSTED and self.status == self.Status.POSTED:
                # posted entries are immutable: only non-financial metadata may not change either.
                changed = any(
                    getattr(self, f) != getattr(existing, f)
                    for f in ["amount", "currency", "is_debit", "account_id", "entry_group", "status"]
                )
                if changed:
                    from django.core.exceptions import ValidationError
                    raise ValidationError("Posted ledger entries are immutable. Use a reversal entry instead.")
        super().save(*args, **kwargs)
        if self.status == self.Status.POSTED and not self.posted_at:
            self.posted_at = timezone.now()
            LedgerEntry.objects.filter(pk=self.pk).update(posted_at=self.posted_at)

    def delete(self, *args, **kwargs):
        if self.pk and self.status == self.Status.POSTED:
            from django.core.exceptions import ValidationError
            raise ValidationError("Posted ledger entries cannot be deleted. Use a reversal entry instead.")
        return super().delete(*args, **kwargs)


class FxRate(models.Model):
    """Snapshot of an exchange rate used for an explicit currency conversion.

    Live rates are never invented; a rate must come from a verified source or be
    admin-entered with provenance. Both sides of an FX transaction are recorded.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    base_currency = models.CharField(max_length=3)
    quote_currency = models.CharField(max_length=3)
    rate = models.DecimalField(max_digits=20, decimal_places=10, help_text="1 base_currency = rate quote_currency.")
    source = models.CharField(max_length=80, blank=True, help_text="Provider or 'admin' for manual rates.")
    quoted_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-quoted_at"]
        constraints = [
            models.UniqueConstraint(fields=["base_currency", "quote_currency", "quoted_at"], name="unique_fx_rate_snapshot"),
        ]
        indexes = [models.Index(fields=["base_currency", "quote_currency", "quoted_at"])]
    def __str__(self):
        return f"1 {self.base_currency} = {self.rate} {self.quote_currency} ({self.source})"

    def delete(self, *args, **kwargs):
        if self.pk:
            from django.core.exceptions import ValidationError
            raise ValidationError("FX rate snapshots are immutable records. Do not delete; create a corrected snapshot instead.")
        return super().delete(*args, **kwargs)
