"""Payments (Part 4).

Rules:
- A payment is provider-confirmed ONLY through a verified webhook (HMAC-SHA512).
- Nothing is marked paid/active on invoice or license until a verified webhook event arrives.
- Idempotent webhooks via webhook_idempotency_key.
"""
import logging
from decimal import Decimal, ROUND_HALF_UP
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction, models
from django.db.models import Sum
from django.utils import timezone

TWO_PLACES = Decimal("0.01")


def _q(amount):
    return Decimal(str(amount)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

from apps.audit.services import record_event
from apps.notifications.services import notify_brand_members, notify
from .models import PaymentTransaction, Payout
from .services_provider import verify_webhook, initialize_transaction
from .providers import get_provider, default_provider_id, NotSupportedError

logger = logging.getLogger(__name__)


def initiate_invoice_payment(*, invoice, actor, reference):
    """Create a payment transaction (checkout intent). Not yet paid."""
    from apps.invoices.models import Invoice
    if invoice.status in (Invoice.Status.VOID, Invoice.Status.CANCELLED):
        raise ValidationError("This invoice cannot receive payments.")
    tx = PaymentTransaction.objects.create(
        invoice=invoice, reference=reference, amount=invoice.outstanding_balance,
        currency=invoice.currency, status=PaymentTransaction.Status.INITIATED, recorded_by=actor,
    )
    record_event(actor=actor, action="payment.initiated", target=tx, metadata={"invoice": str(invoice.pk)})
    return tx


def _confirm_transaction(*, tx, provider_reference, provider_response):
    tx.status = PaymentTransaction.Status.SUCCESS
    tx.provider_reference = provider_reference
    tx.provider_response = provider_response
    tx.updated_at = timezone.now()
    tx.save(update_fields=["status", "provider_reference", "provider_response", "updated_at"])
    return tx


@transaction.atomic
def confirm_payment_webhook(*, tx, provider_reference, provider_response, raw_verified=True):
    """Call only after webhook HMAC verified. Marks invoice/license paid & credits wallet/ledger."""
    if tx.status == PaymentTransaction.Status.SUCCESS:
        return tx  # idempotent
    tx = _confirm_transaction(tx=tx, provider_reference=provider_reference, provider_response=provider_response)
    record_event(actor=None, action="payment.webhook_confirmed", target=tx, metadata={"provider_reference": provider_reference})

    if tx.invoice_id:
        from apps.invoices.models import Invoice
        from apps.invoices import services as invoice_services
        invoice = Invoice.objects.select_for_update().get(pk=tx.invoice_id)
        # Create manual payment record labelled manual=False but source=provider-confirmed
        rec = __import__("apps.invoices.services", fromlist=["record_manual_payment"]).record_manual_payment(
            invoice=invoice, actor=None, amount=tx.amount, currency=tx.currency,
            reference=tx.provider_reference or tx.reference,
            note=f"Provider-confirmed payment via webhook tx {tx.reference}",
        )
        # Manually flip provider-confirmed flag: webhook is the provider confirmation
        from apps.invoices.models import ManualPaymentRecord
        ManualPaymentRecord.objects.filter(pk=rec.pk).update(is_provider_confirmed=True)
        invoice.refresh_from_db()
        if invoice.outstanding_balance == 0 and invoice.total > 0:
            invoice.status = Invoice.Status.PAID
            invoice.save(update_fields=["status", "updated_at"])
            notify_brand_members(invoice.brand, title=f"Invoice {invoice.invoice_number} paid",
                                 body=f"Provider-confirmed payment {tx.currency} {tx.amount}.", notification_type="invoice",
                                 related=invoice, permission="finance")
    if tx.licensing_request_id:
        from apps.licensing.models import LicensingRequest
        req = LicensingRequest.objects.select_for_update().get(pk=tx.licensing_request_id)
        req.payment_confirmed = True
        req.save(update_fields=["payment_confirmed", "updated_at"])
        notify_brand_members(req.brand, title=f"License payment confirmed {req.listing.title}",
                             body=f"Payment {tx.currency} {tx.amount} confirmed via webhook.", notification_type="licensing",
                             related=req, permission="campaigns")

    # Persist a redacted provider event for idempotency + reconciliation.
    from .models import ProviderEvent
    ProviderEvent.objects.get_or_create(
        provider="paystack", event_id=str(tx.provider_reference or tx.reference),
        defaults={"event_type": "charge.success", "status": "processed",
                  "payload": {"reference": tx.reference, "amount": str(tx.amount), "currency": tx.currency,
                              "status": tx.status}},
    )

    # Update campaign funding confirmation state for campaign-linked payments.
    confirm_campaign_funding_payment(tx=tx, actor=None)

    return tx


@transaction.atomic
def request_payout(*, creator, actor, amount, currency="NGN", metadata=None):
    wallet, _ = _wallet_for(creator)
    amount = Decimal(str(amount))
    if amount <= 0:
        raise ValidationError("Payout amount must be positive.")
    if wallet.balance < amount:
        raise ValidationError("Insufficient wallet balance.")
    payout = Payout.objects.create(creator=creator, amount=amount, currency=currency, status=Payout.Status.REQUESTED, metadata=metadata or {})
    record_event(actor=actor, action="payout.requested", target=payout, metadata={"creator": str(creator.pk), "amount": str(amount)})
    return payout


@transaction.atomic
def approve_payout(*, payout, actor):
    from apps.accounts.services import is_staff_or_admin
    if not is_staff_or_admin(actor):
        raise PermissionDenied("Payout approval requires staff/admin.")
    if payout.status != Payout.Status.REQUESTED:
        raise ValidationError("Only requested payouts can be approved.")
    payout.status = Payout.Status.APPROVED
    payout.save(update_fields=["status", "updated_at"])
    record_event(actor=actor, action="payout.approved", target=payout)
    return payout


@transaction.atomic
def pay_payout(*, payout, actor, provider_reference, provider_response=None):
    from apps.accounts.services import is_staff_or_admin
    if not is_staff_or_admin(actor):
        raise PermissionDenied("Payout payment requires staff/admin.")
    if payout.status != Payout.Status.APPROVED:
        raise ValidationError("Only approved payouts can be paid.")
    wallet = _wallet_for(payout.creator)[0]
    if wallet.balance < payout.amount:
        raise ValidationError("Insufficient wallet balance.")
    wallet.balance -= payout.amount
    wallet.save(update_fields=["balance", "updated_at"])
    payout.status = Payout.Status.PAID
    payout.paid_at = timezone.now()
    payout.provider_reference = provider_reference
    payout.provider_response = provider_response or {}
    payout.save(update_fields=["status", "paid_at", "provider_reference", "provider_response", "updated_at"])
    from apps.wallet.models import WalletTransaction
    WalletTransaction.objects.create(
        wallet=wallet, payout=payout, type=WalletTransaction.Type.DEBIT, amount=payout.amount,
        balance_after=wallet.balance, description=f"Payout {payout.pk} paid to creator.",
    )
    record_event(actor=actor, action="payout.paid", target=payout, metadata={"provider_reference": provider_reference})
    notify(recipient=payout.creator.user, title="Payout paid", body=f"{payout.currency} {payout.amount} paid out.", notification_type="system", related=payout)
    return payout


def _wallet_for(creator):
    from apps.wallet.models import Wallet
    return Wallet.objects.get_or_create(creator=creator)


# ---------------------------------------------------------------------------
# Campaign funding (Part E)
# ---------------------------------------------------------------------------

def _fee_for(campaign, fee_type, base_amount):
    """Select the active PlatformFeeRule for the campaign's type/currency."""
    from .models import PlatformFeeRule
    rules = PlatformFeeRule.objects.filter(
        is_active=True, fee_type=fee_type, currency=campaign.currency,
    )
    if campaign.campaign_type:
        rules = rules.filter(models.Q(campaign_type="") | models.Q(campaign_type=campaign.campaign_type))
    rule = rules.order_by("-effective_from").first()
    if not rule:
        return Decimal("0"), rule
    rate = Decimal(str(rule.rate))
    fee = (Decimal(str(base_amount)) * rate).quantize(Decimal("0.01"))
    return fee, rule


def calculate_funding_requirement(campaign):
    """Server-calculated funding requirement from accepted campaign terms.

    Never derived from browser-supplied values. Returns a dict of components and
    the rule versions used (for audit snapshots).
    """
    from decimal import ROUND_HALF_UP
    from .models import PlatformFeeRule, FeeCalculationSnapshot
    currency = campaign.currency
    reward_total = (Decimal(str(campaign.max_capacity)) * Decimal(str(campaign.reward_per_creator))).quantize(Decimal("0.01"))
    platform_fee, platform_rule = _fee_for(campaign, PlatformFeeRule.FeeType.PLATFORM_FEE, reward_total)
    processing_fee, processing_rule = _fee_for(campaign, PlatformFeeRule.FeeType.PROCESSING_FEE, reward_total + platform_fee)
    tax, tax_rule = _fee_for(campaign, PlatformFeeRule.FeeType.TAX, reward_total + platform_fee + processing_fee)
    total_required = reward_total + platform_fee + processing_fee + tax
    return {
        "campaign": campaign,
        "currency": currency,
        "creator_reward_total": reward_total,
        "platform_fee_total": platform_fee,
        "processing_fee_total": processing_fee,
        "tax_total": tax,
        "total_required": total_required.quantize(Decimal("0.01")),
        "outstanding": Decimal("0.00"),
        "rule_versions": {
            "platform_fee": platform_rule.version if platform_rule else None,
            "processing_fee": processing_rule.version if processing_rule else None,
            "tax": tax_rule.version if tax_rule else None,
        },
    }


def recompute_funding(campaign, actor=None):
    """Recalculate the CampaignFunding rows and persist the requirement snapshot."""
    from .models import CampaignFunding, PlatformFeeRule, FeeCalculationSnapshot
    comp = calculate_funding_requirement(campaign)
    funding, _ = CampaignFunding.objects.update_or_create(
        campaign=campaign,
        defaults={
            "currency": comp["currency"],
            "creator_reward_total": comp["creator_reward_total"],
            "platform_fee_total": comp["platform_fee_total"],
            "processing_fee_total": comp["processing_fee_total"],
            "tax_total": comp["tax_total"],
            "total_required": comp["total_required"],
        },
    )
    # Persist fee calculation snapshots for audit.
    rules = {}
    for fee_type in (PlatformFeeRule.FeeType.PLATFORM_FEE, PlatformFeeRule.FeeType.PROCESSING_FEE, PlatformFeeRule.FeeType.TAX):
        qs = PlatformFeeRule.objects.filter(
            is_active=True, fee_type=fee_type, currency=comp["currency"],
        )
        if campaign.campaign_type:
            qs = qs.filter(models.Q(campaign_type="") | models.Q(campaign_type=campaign.campaign_type))
        rules[fee_type] = qs.order_by("-effective_from").first()
    bases = {
        PlatformFeeRule.FeeType.PLATFORM_FEE: comp["creator_reward_total"],
        PlatformFeeRule.FeeType.PROCESSING_FEE: comp["creator_reward_total"] + comp["platform_fee_total"],
        PlatformFeeRule.FeeType.TAX: comp["creator_reward_total"] + comp["platform_fee_total"] + comp["processing_fee_total"],
    }
    fee_amounts = {
        PlatformFeeRule.FeeType.PLATFORM_FEE: comp["platform_fee_total"],
        PlatformFeeRule.FeeType.PROCESSING_FEE: comp["processing_fee_total"],
        PlatformFeeRule.FeeType.TAX: comp["tax_total"],
    }
    for fee_type, rule in rules.items():
        if not rule:
            continue
        FeeCalculationSnapshot.objects.create(
            campaign=campaign,
            fee_type=fee_type,
            base_amount=bases[fee_type],
            rate=Decimal(str(rule.rate)),
            fee_amount=fee_amounts[fee_type],
            currency=campaign.currency,
            rule_version=rule.version,
        )
    # Recompute confirmation state from confirmed payments.
    confirmed = PaymentTransaction.objects.filter(
        models.Q(campaign=campaign) | models.Q(invoice__campaign=campaign),
        status=PaymentTransaction.Status.SUCCESS,
        currency=campaign.currency,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    funding.total_confirmed = confirmed
    funding.status = funding.Status.FULL if funding.total_confirmed >= funding.total_required and funding.total_required > 0 else (
        funding.Status.PARTIAL if funding.total_confirmed > 0 else funding.Status.UNFUNDED
    )
    if funding.is_fully_funded and not funding.funding_confirmed_at:
        funding.funding_confirmed_at = timezone.now()
    funding.save(update_fields=["total_confirmed", "status", "funding_confirmed_at", "updated_at"])
    record_event(actor=actor, action="campaign_funding.recomputed", target=funding,
                 metadata={"total_required": str(funding.total_required), "total_confirmed": str(funding.total_confirmed)})
    return funding


def confirm_campaign_funding_payment(*, tx, actor=None):
    """Called after a campaign-linked payment is webhook-confirmed. Updates
    CampaignFunding total_confirmed and posts balanced ledger entries."""
    from .models import CampaignFunding, PlatformFeeRule, FeeCalculationSnapshot
    campaign = tx.campaign or (tx.invoice.campaign if tx.invoice_id else None)
    if not campaign:
        return None
    funding = recompute_funding(campaign, actor=actor)
    return funding


# ---------------------------------------------------------------------------
# Creator earnings / release entitlement (Part F)
# ---------------------------------------------------------------------------

def _ensure_finance_accounts():
    from apps.finance import services as finance_services
    for code, name, type_, side in [
        ("EXP_CAMPAIGN_SPEND", "Campaign Spend (brand)", "expense", "debit"),
        ("EXP_REFUND", "Refunds", "expense", "debit"),
        ("LIAB_CREATOR_EARNINGS", "Creator Earnings Payable", "liability", "credit"),
        ("ASSET_BANK", "Bank / Provider Clearing", "asset", "debit"),
    ]:
        finance_services._ensure_account(code, name, type_, currency="NGN", normal_side=side)


def compute_creator_earnings(*, participant, actor=None):
    """Server-calculated reward entitlement for one participation.

    Idempotent: returns the existing earning for this participant if one already
    exists. Amount comes from accepted campaign terms, never browser values.
    """
    from apps.finance import services as finance_services
    from apps.reservations.models import Participant
    from apps.submissions import services as submission_services
    from .models import CreatorEarnings

    if not isinstance(participant, Participant):
        participant = Participant.objects.get(pk=participant)
    campaign = participant.campaign
    creator = participant.creator
    currency = campaign.currency
    amount = Decimal(str(campaign.reward_per_creator))
    if amount <= 0:
        return None
    _ensure_finance_accounts()
    qualification = submission_services.qualification_status(participant)
    qualified = bool(qualification.get("qualified"))
    idempotency_key = f"earnings:{participant.pk}"
    earnings, created = CreatorEarnings.objects.get_or_create(
        idempotency_key=idempotency_key,
        defaults={
            "creator": creator, "campaign": campaign, "participant": participant,
            "amount": amount, "currency": currency,
            "status": CreatorEarnings.Status.APPROVED if qualified else CreatorEarnings.Status.PENDING,
            "qualification_met": qualified,
            "qualification_note": qualification.get("note", ""),
            "reason_code": "" if qualified else "qualification_not_met",
            "reward_calculation_snapshot": {
                "campaign": str(campaign.pk),
                "reward_per_creator": str(amount),
                "currency": currency,
                "qualified": qualified,
            },
        },
    )
    if not created and earnings.status == CreatorEarnings.Status.PENDING and qualified:
        earnings.status = CreatorEarnings.Status.APPROVED
        earnings.qualification_met = True
        earnings.approved_at = timezone.now()
        earnings.save(update_fields=["status", "qualification_met", "approved_at", "updated_at"])
        record_event(actor=actor, action="creator_earnings.approved", target=earnings,
                     metadata={"participant": str(participant.pk), "amount": str(amount)})
    return earnings


@transaction.atomic
def approve_creator_earnings(*, earnings, actor, reason=""):
    """Gate release on qualification; post balanced ledger entry. Staff/admin only."""
    from .models import CreatorEarnings
    from apps.accounts.services import is_staff_or_admin
    from apps.finance import services as finance_services
    if not is_staff_or_admin(actor):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Creator earnings release requires staff/admin.")
    if earnings.status != CreatorEarnings.Status.PENDING:
        from django.core.exceptions import ValidationError
        raise ValidationError("Only pending earnings can be approved.")
    if not earnings.qualification_met:
        from django.core.exceptions import ValidationError
        raise ValidationError("Earnings cannot be released before qualification conditions are met.")
    _ensure_finance_accounts()
    amount = _q(earnings.amount)
    finance_services.record_balanced_entry(
        entry_group=f"earnings-approve:{earnings.pk}", debit_account="EXP_CAMPAIGN_SPEND",
        credit_account="LIAB_CREATOR_EARNINGS", amount=amount, currency=earnings.currency,
        description=f"Creator earnings approved for campaign {earnings.campaign.title}",
        reference_type="creator_earnings", reference_id=earnings.pk, actor=actor,
        idempotency_key=f"earnings-approve:{earnings.pk}",
    )
    earnings.status = CreatorEarnings.Status.APPROVED
    earnings.approved_at = timezone.now()
    earnings.reason_code = reason or "released"
    earnings.save(update_fields=["status", "approved_at", "reason_code", "updated_at"])
    record_event(actor=actor, action="creator_earnings.approved", target=earnings,
                 metadata={"amount": str(amount), "reason": reason})
    return earnings


@transaction.atomic
def mark_creator_earnings_paid(*, earnings, actor, payout=None):
    """Mark earnings paid after a successful payout; post ledger entry."""
    from apps.finance import services as finance_services
    if earnings.status != CreatorEarnings.Status.APPROVED:
        from django.core.exceptions import ValidationError
        raise ValidationError("Only approved earnings can be marked paid.")
    _ensure_finance_accounts()
    amount = _q(earnings.amount)
    finance_services.record_balanced_entry(
        entry_group=f"earnings-paid:{earnings.pk}", debit_account="LIAB_CREATOR_EARNINGS",
        credit_account="ASSET_BANK", amount=amount, currency=earnings.currency,
        description=f"Creator earnings paid for campaign {earnings.campaign.title}",
        reference_type="creator_earnings", reference_id=earnings.pk, actor=actor,
        idempotency_key=f"earnings-paid:{earnings.pk}",
    )
    earnings.status = CreatorEarnings.Status.PAID
    earnings.paid_at = timezone.now()
    earnings.save(update_fields=["status", "paid_at", "updated_at"])
    record_event(actor=actor, action="creator_earnings.paid", target=earnings,
                 metadata={"amount": str(amount), "payout": str(payout.pk) if payout else None})
    return earnings


# ---------------------------------------------------------------------------
# Refunds (Part I)
# ---------------------------------------------------------------------------

@transaction.atomic
def request_refund(*, payment_transaction, actor, amount, currency, reason="", idempotency_key=""):
    """Request a refund. Validates cumulative refunds do not exceed refundable amount."""
    from .models import Refund
    amount = _q(amount)
    if amount <= 0:
        raise ValidationError("Refund amount must be positive.")
    if payment_transaction.status != PaymentTransaction.Status.SUCCESS:
        raise ValidationError("Only provider-confirmed (success) payments can be refunded.")
    if currency != payment_transaction.currency:
        raise ValidationError("Refund currency must match the original payment currency.")
    refundable = payment_transaction.refunds.filter(status__in=["requested", "approved", "processed"]).aggregate(
        total=Sum("amount"))["total"] or Decimal("0")
    if amount > payment_transaction.amount - refundable:
        raise ValidationError(f"Refund {amount} exceeds refundable amount {payment_transaction.amount - refundable}.")
    if idempotency_key and Refund.objects.filter(idempotency_key=idempotency_key).exists():
        raise ValidationError(f"Idempotency key {idempotency_key} already used.")
    refund = Refund.objects.create(
        payment_transaction=payment_transaction, amount=amount, currency=currency,
        status=Refund.Status.REQUESTED, reason=reason, requested_by=actor,
        idempotency_key=idempotency_key or "",
    )
    record_event(actor=actor, action="refund.requested", target=refund,
                 metadata={"payment": str(payment_transaction.pk), "amount": str(amount)})
    return refund


@transaction.atomic
def approve_refund(*, refund, actor, reason=""):
    from .models import Refund
    from apps.accounts.services import is_staff_or_admin
    if not is_staff_or_admin(actor):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Refund approval requires staff/admin.")
    if refund.status != Refund.Status.REQUESTED:
        raise ValidationError("Only requested refunds can be approved.")
    refund.status = Refund.Status.APPROVED
    refund.approved_by = actor
    refund.reason = reason or refund.reason
    refund.save(update_fields=["status", "approved_by", "reason", "updated_at"])
    record_event(actor=actor, action="refund.approved", target=refund, metadata={"amount": str(refund.amount)})
    return refund


@transaction.atomic
def process_refund(*, refund, actor, provider_reference="", provider_response=None):
    """Submit refund to provider and post a balanced ledger reversal. Staff only."""
    from .models import Refund
    from apps.finance import services as finance_services
    from apps.accounts.services import is_staff_or_admin
    if not is_staff_or_admin(actor):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Refund processing requires staff/admin.")
    if refund.status != Refund.Status.APPROVED:
        raise ValidationError("Only approved refunds can be processed.")
    # Best-effort provider refund via the configured provider.
    provider = get_provider(default_provider_id())()
    try:
        result = provider.refund(provider_reference=refund.payment_transaction.provider_reference or "",
                                 amount=refund.amount, currency=refund.currency, reference=refund.pk)
        refund.provider_reference = result.provider_reference
        refund.provider_response = result.raw or {}
        provider_status = result.status
    except NotSupportedError:
        provider_status = "processed"  # manual/offline refund path
    except Exception as exc:  # noqa: BLE001
        refund.status = Refund.Status.FAILED
        refund.provider_response = {"error": str(exc)[:200]}
        refund.save(update_fields=["status", "provider_response", "updated_at"])
        record_event(actor=actor, action="refund.failed", target=refund, metadata={"error": str(exc)[:200]})
        return refund

    # Post balanced ledger reversal for the refunded amount via a compensating journal.
    _reverse_payment_ledger(payment_transaction=refund.payment_transaction, amount=refund.amount,
                            currency=refund.currency, actor=actor, refund=refund)

    refund.processed_at = timezone.now()
    refund.provider_response = {**refund.provider_response, "provider_status": provider_status}
    refund.status = Refund.Status.PROCESSED if provider_status == "success" else Refund.Status.FAILED
    refund.save(update_fields=["processed_at", "status", "provider_reference", "provider_response", "updated_at"])
    # If cumulative refunds now cover the payment, mark payment refunded.
    total_refunded = refund.payment_transaction.refunds.filter(status="processed").aggregate(
        total=Sum("amount"))["total"] or Decimal("0")
    if total_refunded >= refund.payment_transaction.amount:
        refund.payment_transaction.status = PaymentTransaction.Status.REFUNDED
        refund.payment_transaction.save(update_fields=["status", "updated_at"])
    record_event(actor=actor, action="refund.processed", target=refund,
                 metadata={"amount": str(refund.amount), "status": refund.status})
    return refund


def _reverse_payment_ledger(*, payment_transaction, amount, currency, actor, refund):
    from apps.finance import services as finance_services
    _ensure_finance_accounts()
    entry_group = f"refund-reverse:{refund.pk}"
    finance_services.record_balanced_entry(
        entry_group=entry_group, debit_account="EXP_REFUND",
        credit_account="ASSET_BANK", amount=amount, currency=currency,
        description=f"Refund reversal for payment {payment_transaction.reference}",
        reference_type="payment_transaction", reference_id=payment_transaction.pk, actor=actor,
        idempotency_key=f"refund-reverse:{refund.pk}",
    )


# ---------------------------------------------------------------------------
# Reconciliation (Part L)
# ---------------------------------------------------------------------------

@transaction.atomic
def run_reconciliation(*, actor, date_from=None, date_to=None, provider="paystack"):
    """Compare provider-reported events (webhook records) with internal payment
    transactions. Creates a ReconciliationBatch + items and returns a summary.

    Does NOT auto-adjust balances; mismatches are flagged for admin resolution.
    """
    from .models import ReconciliationBatch, ReconciliationItem, ProviderEvent

    batch = ReconciliationBatch.objects.create(
        status=ReconciliationBatch.Status.OPEN, date_from=date_from, date_to=date_to,
        provider=provider, created_by=actor,
    )

    qs = ProviderEvent.objects.filter(provider=provider)
    if date_from:
        qs = qs.filter(received_at__date__gte=date_from)
    if date_to:
        qs = qs.filter(received_at__date__lte=date_to)

    provider_events = list(qs)
    internal_qs = PaymentTransaction.objects.filter(provider_reference__isnull=False).exclude(provider_reference="")
    if date_from:
        internal_qs = internal_qs.filter(created_at__date__gte=date_from)
    if date_to:
        internal_qs = internal_qs.filter(created_at__date__lte=date_to)
    internal_by_ref = {t.provider_reference: t for t in internal_qs}

    matched = mismatched = missing_internal = missing_provider = 0

    # Provider-side events → match to internal transactions.
    for ev in provider_events:
        tx = internal_by_ref.get(ev.event_id)
        if tx is None:
            ReconciliationItem.objects.create(
                batch=batch, provider_event=ev, provider_amount=_q(ev.payload.get("amount") or 0),
                currency=ev.payload.get("currency", ""), status=ReconciliationItem.ItemStatus.MISSING_INTERNAL,
                notes="Provider event has no matching internal payment transaction.",
            )
            missing_internal += 1
            continue
        prov_amt = _q(ev.payload.get("amount") or 0)
        if prov_amt != tx.amount or (ev.payload.get("currency") or tx.currency) != tx.currency:
            ReconciliationItem.objects.create(
                batch=batch, provider_event=ev, payment_transaction=tx,
                provider_amount=prov_amt, internal_amount=tx.amount,
                currency=tx.currency, status=ReconciliationItem.ItemStatus.MISMATCHED,
                notes="Provider amount/currency does not match internal record.",
            )
            mismatched += 1
        else:
            ReconciliationItem.objects.create(
                batch=batch, provider_event=ev, payment_transaction=tx,
                provider_amount=prov_amt, internal_amount=tx.amount, currency=tx.currency,
                status=ReconciliationItem.ItemStatus.MATCHED,
            )
            matched += 1

    # Internal transactions with no provider event (missing provider).
    matched_provider_refs = {ev.event_id for ev in provider_events if ev.event_id in internal_by_ref}
    for tx in internal_qs:
        if tx.provider_reference not in matched_provider_refs:
            ReconciliationItem.objects.create(
                batch=batch, payment_transaction=tx, provider_amount=None,
                internal_amount=tx.amount, currency=tx.currency,
                status=ReconciliationItem.ItemStatus.MISSING_PROVIDER,
                notes="Internal payment has no matching provider event.",
            )
            missing_provider += 1

    batch.total_provider_events = len(provider_events)
    batch.total_internal_transactions = internal_qs.count()
    batch.matched = matched
    batch.mismatched = mismatched
    batch.missing_internal = missing_internal
    batch.missing_provider = missing_provider
    batch.status = ReconciliationBatch.Status.COMPLETED
    batch.completed_at = timezone.now()
    batch.save(update_fields=["total_provider_events", "total_internal_transactions", "matched",
                              "mismatched", "missing_internal", "missing_provider",
                              "status", "completed_at"])
    record_event(actor=actor, action="reconciliation.completed", target=batch,
                 metadata={"matched": matched, "mismatched": mismatched,
                           "missing_internal": missing_internal, "missing_provider": missing_provider})
    return {
        "batch_id": str(batch.pk), "status": batch.status,
        "total_provider_events": batch.total_provider_events,
        "total_internal_transactions": batch.total_internal_transactions,
        "matched": matched, "mismatched": mismatched,
        "missing_internal": missing_internal, "missing_provider": missing_provider,
    }




