"""Wallet & payout funding (Part 4).

Rules:
- Wallet credited only from confirmed escrow release / confirmed provider payment.
- Payout REQUESTED→APPROVED(staff)→PAID(provider); PAID debits wallet.
- Never credit wallet for unconfirmed invoice/license revenue.
"""
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db import transaction
from apps.audit.services import record_event
from .models import Wallet, WalletTransaction
from apps.payments.models import Payout


@transaction.atomic
def credit_wallet(*, creator, amount, payout=None, description="", actor=None):
    amount = Decimal(str(amount))
    if amount <= 0:
        raise ValidationError("Credit amount must be positive.")
    wallet, _ = Wallet.objects.get_or_create(creator=creator)
    wallet.balance += amount
    wallet.save(update_fields=["balance", "updated_at"])
    WalletTransaction.objects.create(wallet=wallet, payout=payout, type=WalletTransaction.Type.CREDIT, amount=amount,
                                     balance_after=wallet.balance, description=description)
    record_event(actor=actor, action="wallet.credited", target=wallet, metadata={"amount": str(amount), "payout": str(payout.pk) if payout else None})
    return wallet


@transaction.atomic
def debit_wallet(*, creator, amount, payout=None, description="", actor=None):
    amount = Decimal(str(amount))
    if amount <= 0:
        raise ValidationError("Debit amount must be positive.")
    wallet = Wallet.objects.filter(creator=creator).first()
    if not wallet or wallet.balance < amount:
        raise ValidationError("Insufficient wallet balance.")
    wallet.balance -= amount
    wallet.save(update_fields=["balance", "updated_at"])
    WalletTransaction.objects.create(wallet=wallet, payout=payout, type=WalletTransaction.Type.DEBIT, amount=amount,
                                     balance_after=wallet.balance, description=description)
    record_event(actor=actor, action="wallet.debited", target=wallet, metadata={"amount": str(amount), "payout": str(payout.pk) if payout else None})
    return wallet
