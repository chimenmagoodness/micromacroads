"""Double-entry ledger + escrow custody/release (Part 4 finance).

Rules:
- Every credit row must have a matching debit row in the same entry_group (balanced per currency).
- Posted entries are immutable; corrections use compensating reversal entries.
- Idempotency keys prevent duplicate postings from retries/webhooks.
- Nothing moves without a recorded, balanced ledger entry.
"""
import uuid
import uuid
from decimal import Decimal, ROUND_HALF_UP
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.audit.services import record_event
from .models import LedgerAccount, LedgerEntry

TWO_PLACES = Decimal("0.01")


def _q(amount):
    return Decimal(str(amount)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _ensure_account(code, name, type_, currency="NGN", normal_side="debit"):
    acct, _ = LedgerAccount.objects.get_or_create(
        code=code,
        defaults={"name": name, "type": type_, "currency": currency, "normal_side": normal_side},
    )
    return acct


def seed_chart_of_accounts():
    """Idempotently seed the default chart of accounts. Accounting review recommended before production use."""
    accounts = [
        # Assets
        ("ASSET_BANK", "Bank / Provider Clearing", LedgerAccount.Type.ASSET, "NGN", LedgerAccount.NormalSide.DEBIT),
        ("ASSET_ESCROW_HELD", "Escrow Funds Held", LedgerAccount.Type.ASSET, "NGN", LedgerAccount.NormalSide.DEBIT),
        ("ASSET_CREATOR_RECEIVABLE", "Creator Receivable", LedgerAccount.Type.ASSET, "NGN", LedgerAccount.NormalSide.DEBIT),
        ("ASSET_PAYOUT_RESERVE", "Payout Reserve", LedgerAccount.Type.ASSET, "NGN", LedgerAccount.NormalSide.DEBIT),
        # Liabilities
        ("LIAB_ESCROW", "Escrow Liability (creator payable)", LedgerAccount.Type.LIABILITY, "NGN", LedgerAccount.NormalSide.CREDIT),
        ("LIAB_CREATOR_EARNINGS", "Creator Earnings Payable", LedgerAccount.Type.LIABILITY, "NGN", LedgerAccount.NormalSide.CREDIT),
        ("LIAB_REFUND", "Refund Liability", LedgerAccount.Type.LIABILITY, "NGN", LedgerAccount.NormalSide.CREDIT),
        ("LIAB_PLATFORM_FEE_PAYABLE", "Platform Fee Collected", LedgerAccount.Type.LIABILITY, "NGN", LedgerAccount.NormalSide.CREDIT),
        # Equity
        ("EQUITY_RETAINED", "Retained Earnings", LedgerAccount.Type.EQUITY, "NGN", LedgerAccount.NormalSide.CREDIT),
        # Revenue
        ("REV_PLATFORM_FEE", "Platform Fee Revenue", LedgerAccount.Type.REVENUE, "NGN", LedgerAccount.NormalSide.CREDIT),
        ("REV_CREATOR_PAYOUT", "Creator Payout Clearing", LedgerAccount.Type.REVENUE, "NGN", LedgerAccount.NormalSide.CREDIT),
        # Expenses
        ("EXP_CAMPAIGN_SPEND", "Campaign Spend (brand)", LedgerAccount.Type.EXPENSE, "NGN", LedgerAccount.NormalSide.DEBIT),
        ("EXP_PROCESSING_FEE", "Payment Processing Expense", LedgerAccount.Type.EXPENSE, "NGN", LedgerAccount.NormalSide.DEBIT),
        ("EXP_REFUND", "Refund Expense", LedgerAccount.Type.EXPENSE, "NGN", LedgerAccount.NormalSide.DEBIT),
    ]
    created = []
    for code, name, type_, currency, normal_side in accounts:
        acct = _ensure_account(code, name, type_, currency=currency, normal_side=normal_side)
        created.append(acct)
    return created


def _entry(*, entry_group, account_code, amount, is_debit, currency="NGN", description="", reference_type="", reference_id="", actor=None, idempotency_key="", status=LedgerEntry.Status.POSTED, reversal_of=None):
    acct = LedgerAccount.objects.filter(code=account_code).first()
    if not acct:
        raise ValidationError(f"Ledger account {account_code} not configured.")
    if acct.currency != currency:
        raise ValidationError(f"Account {account_code} currency is {acct.currency}, not {currency}.")
    return LedgerEntry.objects.create(
        entry_group=entry_group, account=acct, amount=amount, currency=currency, is_debit=is_debit,
        description=description, reference_type=reference_type, reference_id=str(reference_id) if reference_id else "",
        created_by=actor, idempotency_key=idempotency_key or "", status=status, reversal_of=reversal_of,
    )


def _group_totals(entry_group, currency):
    qs = LedgerEntry.objects.filter(entry_group=entry_group, currency=currency)
    debits = qs.filter(is_debit=True).aggregate(s=Sum("amount"))["s"] or Decimal("0")
    credits = qs.filter(is_debit=False).aggregate(s=Sum("amount"))["s"] or Decimal("0")
    return _q(debits), _q(credits)


def _assert_balanced(entry_group, currency):
    debits, credits = _group_totals(entry_group, currency)
    if debits != credits:
        raise ValidationError(
            f"Ledger journal {entry_group} ({currency}) is not balanced: debits={debits} credits={credits}."
        )


@transaction.atomic
def record_balanced_entry(*, entry_group, debit_account, credit_account, amount, currency="NGN", description="", reference_type="", reference_id="", actor=None, idempotency_key=""):
    """Create one balanced debit+credit pair in a journal. Rejects if idempotency_key already used for this group."""
    amount = _q(amount)
    if amount <= 0:
        raise ValidationError("Ledger amount must be positive.")
    if idempotency_key and LedgerEntry.objects.filter(idempotency_key=idempotency_key).exists():
        raise ValidationError(f"Idempotency key {idempotency_key} already used.")
    # Pre-balance check: existing lines in this group/currency plus the new pair must balance.
    existing_d, existing_c = _group_totals(entry_group, currency)
    new_d = existing_d + amount
    new_c = existing_c + amount
    if new_d != new_c:
        raise ValidationError(f"Entry would unbalance journal {entry_group} ({currency}).")
    # Only the debit line carries the journal-level idempotency key (credit mirrors it).
    d = _entry(entry_group=entry_group, account_code=debit_account, amount=amount, is_debit=True,
               currency=currency, description=description, reference_type=reference_type, reference_id=reference_id,
               actor=actor, idempotency_key=idempotency_key)
    c = _entry(entry_group=entry_group, account_code=credit_account, amount=amount, is_debit=False,
               currency=currency, description=description, reference_type=reference_type, reference_id=reference_id,
               actor=actor, idempotency_key="")
    _assert_balanced(entry_group, currency)
    record_event(actor=actor, action="ledger.entry", target=d, metadata={"group": entry_group, "amount": str(amount), "currency": currency})
    return d, c


def post_entry_group(*, entry_group, currency="NGN", actor=None):
    """Post all draft entries in a journal after verifying it balances per currency."""
    qs = LedgerEntry.objects.filter(entry_group=entry_group, currency=currency, status=LedgerEntry.Status.DRAFT)
    if not qs.exists():
        raise ValidationError(f"No draft entries found for journal {entry_group} ({currency}).")
    _assert_balanced(entry_group, currency)
    now = timezone.now()
    updated = qs.update(status=LedgerEntry.Status.POSTED, posted_at=now)
    record_event(actor=actor, action="ledger.journal.posted", target=None,
                 metadata={"group": entry_group, "currency": currency, "posted": updated})
    return updated


@transaction.atomic
def reverse_entry(*, entry, actor, reason="", entry_group=None):
    """Create compensating reversal entries for a posted entry and its journal counterpart.
    Returns the reversal entry for the original entry."""
    if entry.status != entry.Status.POSTED:
        raise ValidationError("Only posted entries can be reversed.")
    entry_group = entry_group or f"reversal:{entry.pk}"
    amount = _q(entry.amount)
    # Find the counterpart entry in the same journal group/currency.
    counterpart = LedgerEntry.objects.filter(
        entry_group=entry.entry_group, currency=entry.currency,
        status=LedgerEntry.Status.POSTED,
    ).exclude(pk=entry.pk).first()
    # Reversal of the original entry (flipped debit/credit).
    reversal = _entry(
        entry_group=entry_group, account_code=entry.account.code, amount=amount, currency=entry.currency,
        is_debit=not entry.is_debit,
        description=f"Reversal of {entry.pk}: {reason or entry.description}",
        reference_type=entry.reference_type, reference_id=entry.reference_id,
        actor=actor, idempotency_key=f"rev:{entry.pk}:{uuid.uuid4().hex[:12]}",
        reversal_of=entry,
    )
    # Reversal of the counterpart entry to keep the journal balanced.
    if counterpart:
        _entry(
            entry_group=entry_group, account_code=counterpart.account.code, amount=_q(counterpart.amount),
            currency=counterpart.currency, is_debit=not counterpart.is_debit,
            description=f"Reversal of {counterpart.pk}: {reason or counterpart.description}",
            reference_type=counterpart.reference_type, reference_id=counterpart.reference_id,
            actor=actor, idempotency_key=f"rev:{counterpart.pk}:{uuid.uuid4().hex[:12]}",
            reversal_of=counterpart,
        )
    _assert_balanced(entry_group, entry.currency)
    record_event(actor=actor, action="ledger.reversal", target=reversal, metadata={"original": str(entry.pk), "reason": reason})
    return reversal


def account_balance(*, account, currency=None):
    """Compute the current balance of an account from posted entries.

    Balance = sum(posted debits) - sum(posted credits) for the account's currency
    (or the requested currency if supplied).
    """
    currency = currency or account.currency
    qs = LedgerEntry.objects.filter(account=account, currency=currency, status=LedgerEntry.Status.POSTED)
    debits = qs.filter(is_debit=True).aggregate(s=Sum("amount"))["s"] or Decimal("0")
    credits = qs.filter(is_debit=False).aggregate(s=Sum("amount"))["s"] or Decimal("0")
    return _q(debits - credits)


def journal_balance(*, entry_group, currency="NGN"):
    """Return (debits, credits, balanced) for a journal group/currency."""
    debits, credits = _group_totals(entry_group, currency)
    return debits, credits, debits == credits


@transaction.atomic
def record_fx_conversion(*, from_account, to_account, amount_base, fx_rate, actor=None):
    """Record an explicit currency conversion using a verified FxRate snapshot.

    Posts two per-currency-balanced journals (base and quote) linked by a shared
    reference; never mixes currencies in one balancing calculation.
    """
    from .models import FxRate, LedgerAccount
    if not isinstance(fx_rate, FxRate):
        fx_rate = FxRate.objects.get(pk=fx_rate)
    amount_base = _q(amount_base)
    if amount_base <= 0:
        raise ValidationError("FX amount must be positive.")
    rate = Decimal(str(fx_rate.rate))
    if rate <= 0:
        raise ValidationError("FX rate must be positive.")
    amount_quote = _q(amount_base * rate)

    base_cur = fx_rate.base_currency
    quote_cur = fx_rate.quote_currency
    if from_account.currency != base_cur:
        raise ValidationError(f"from_account currency is {from_account.currency}, expected base {base_cur}.")
    if to_account.currency != quote_cur:
        raise ValidationError(f"to_account currency is {to_account.currency}, expected quote {quote_cur}.")

    ref = f"fx:{uuid.uuid4().hex[:12]}"
    clearing, _ = LedgerAccount.objects.get_or_create(
        code="FX_CLEARING", defaults={"name": "FX Clearing", "type": LedgerAccount.Type.ASSET,
                                      "currency": base_cur, "normal_side": LedgerAccount.NormalSide.DEBIT},
    )
    # Base currency journal: debit source, credit clearing.
    record_balanced_entry(entry_group=f"{ref}:base", debit_account=from_account.code,
                          credit_account=clearing.code, amount=amount_base, currency=base_cur,
                          description=f"FX conversion {base_cur}→{quote_cur} @ {rate}",
                          reference_type="fx_conversion", reference_id=ref, actor=actor,
                          idempotency_key=f"fx:{ref}:base")
    # Quote currency journal: debit clearing (in quote), credit destination.
    clearing_quote, _ = LedgerAccount.objects.get_or_create(
        code="FX_CLEARING_QUOTE", defaults={"name": "FX Clearing (quote)", "type": LedgerAccount.Type.ASSET,
                                            "currency": quote_cur, "normal_side": LedgerAccount.NormalSide.DEBIT},
    )
    record_balanced_entry(entry_group=f"{ref}:quote", debit_account=clearing_quote.code,
                          credit_account=to_account.code, amount=amount_quote, currency=quote_cur,
                          description=f"FX conversion {base_cur}→{quote_cur} @ {rate}",
                          reference_type="fx_conversion", reference_id=ref, actor=actor,
                          idempotency_key=f"fx:{ref}:quote")
    record_event(actor=actor, action="fx.conversion", target=None,
                 metadata={"ref": ref, "base": base_cur, "quote": quote_cur,
                           "amount_base": str(amount_base), "amount_quote": str(amount_quote), "rate": str(rate)})
    return {"ref": ref, "amount_base": amount_base, "amount_quote": amount_quote, "rate": rate}


def brand_pays_invoice(*, invoice, actor, amount, currency="NGN", entry_group=None):
    """Brand pays invoice: debit campaign spend, credit platform fee revenue."""
    amount = _q(amount)
    entry_group = entry_group or f"invoice:{invoice.pk}"
    return record_balanced_entry(entry_group=entry_group, debit_account="EXP_CAMPAIGN_SPEND",
                                 credit_account="REV_PLATFORM_FEE", amount=amount, currency=currency,
                                 description=f"Invoice {invoice.invoice_number} paid",
                                 reference_type="invoice", reference_id=invoice.pk, actor=actor)


def escrow_hold(*, campaign, amount, currency="NGN", actor, entry_group=None):
    """Brand funds held in escrow liability until deliverable approval releases them to the creator."""
    amount = _q(amount)
    entry_group = entry_group or f"escrow:{campaign.pk}"
    return record_balanced_entry(entry_group=entry_group, debit_account="ASSET_ESCROW_HELD",
                                 credit_account="LIAB_ESCROW", amount=amount, currency=currency,
                                 description=f"Escrow hold for campaign {campaign.title}",
                                 reference_type="campaign", reference_id=campaign.pk, actor=actor)


def escrow_release_to_creator(*, campaign, creator, amount, currency="NGN", actor, entry_group=None):
    """Release escrow to creator: debit escrow liability, credit creator payout clearing."""
    amount = _q(amount)
    entry_group = entry_group or f"escrow-release:{campaign.pk}"
    return record_balanced_entry(entry_group=entry_group, debit_account="LIAB_ESCROW",
                                 credit_account="REV_CREATOR_PAYOUT", amount=amount, currency=currency,
                                 description=f"Escrow release to creator {creator.pk}",
                                 reference_type="campaign", reference_id=campaign.pk, actor=actor)

