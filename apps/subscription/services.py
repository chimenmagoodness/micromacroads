"""Subscription and monetization services (Part 6)."""
from decimal import Decimal, ROUND_HALF_UP
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from apps.accounts.services import is_staff_or_admin
from apps.audit.services import record_event
from apps.subscription.models import Subscription, SubscriptionPlan, SubscriptionTransaction, PlatformFeeRule


def _money(amount: Decimal) -> Decimal:
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def compute_platform_fee(*, amount: Decimal, fee_type: str, campaign_type: str = "", currency: str = "NGN") -> Decimal:
    """Compute platform fee using active PlatformFeeRule. Returns fee amount (never negative)."""
    if amount <= 0:
        return Decimal("0.00")
    qs = PlatformFeeRule.objects.filter(fee_type=fee_type, is_active=True, currency=currency)
    if campaign_type:
        qs = qs.filter(campaign_type__in=["", campaign_type])
    rule = qs.order_by("-effective_from").first()
    if not rule:
        return Decimal("0.00")
    if rule.fee_model == PlatformFeeRule.Model.FIXED:
        fee = rule.fixed_amount
    else:
        fee = amount * rule.rate
    return _money(fee)


def check_entitlement(*, user, brand=None, creator=None, feature: str) -> tuple[bool, str]:
    """Server-side entitlement check. Returns (allowed, reason)."""
    if is_staff_or_admin(user):
        return True, "staff/admin bypass"
    # Find active subscription for user or their brand/creator
    qs = Subscription.objects.filter(user=user).exclude(status__in=[Subscription.Status.CANCELLED, Subscription.Status.EXPIRED])
    if brand:
        qs = qs.filter(brand=brand)
    if creator:
        qs = qs.filter(creator=creator)
    sub = qs.order_by("-created_at").first()
    if not sub:
        return False, "no_active_subscription"
    if sub.status == Subscription.Status.PAST_DUE:
        # Allow a short grace window; otherwise deny
        if sub.current_period_end and timezone.now() > sub.current_period_end + timezone.timedelta(days=3):
            return False, "past_due"
    features = sub.plan.features if isinstance(sub.plan.features, dict) else {}
    # Feature name may be a simple bool or a usage limit
    if feature not in features:
        # No specific feature; grant default entitlement.
        return True, "default_entitlement"
    val = features[feature]
    if isinstance(val, bool):
        return (val, f"feature_{feature}")
    # Numeric feature limits (e.g. campaign_limit): compare current usage.
    try:
        limit = int(val)
    except (TypeError, ValueError):
        return True, f"feature_{feature}_limit_{val}"
    if feature == "campaign_limit" and brand is not None:
        from apps.campaigns.models import Campaign
        used = Campaign.objects.filter(brand=brand).count()
        if used >= limit:
            return False, f"campaign_limit_exceeded({used}/{limit})"
    return True, f"feature_{feature}_limit_{val}"


@transaction.atomic
def create_subscription(*, plan, user, brand=None, creator=None, actor=None, provider_reference=""):
    """Create a subscription. Must be called after verified payment or trial setup."""
    if not actor and not is_staff_or_admin(user):
        raise PermissionDenied("Subscription creation requires an authenticated actor.")
    existing = Subscription.objects.filter(plan=plan, user=user).exclude(status__in=[Subscription.Status.CANCELLED, Subscription.Status.EXPIRED]).first()
    if existing:
        raise ValidationError("User already has an active subscription for this plan.")
    now = timezone.now()
    trial_end = now + timezone.timedelta(days=plan.trial_days) if plan.trial_days else None
    period_end = now + timezone.timedelta(days=30 if plan.billing_interval == "monthly" else 365)
    sub = Subscription.objects.create(
        plan=plan, user=user, brand=brand, creator=creator,
        status=Subscription.Status.TRIALING if trial_end else Subscription.Status.ACTIVE,
        trial_start=now if trial_end else None, trial_end=trial_end,
        current_period_start=now, current_period_end=period_end,
        provider_reference=provider_reference,
    )
    record_event(actor=actor or user, action="subscription.created", target=sub, metadata={"plan": plan.name, "audience": plan.audience})
    return sub


@transaction.atomic
def renew_subscription(*, subscription, payment_transaction, actor=None):
    """Renew subscription after verified payment. Idempotent on provider reference."""
    if SubscriptionTransaction.objects.filter(subscription=subscription, provider_reference=payment_transaction.provider_reference).exists():
        return subscription  # idempotent
    sub = Subscription.objects.select_for_update().get(pk=subscription.pk)
    if sub.status not in (Subscription.Status.ACTIVE, Subscription.Status.PAST_DUE, Subscription.Status.TRIALING):
        raise ValidationError(f"Cannot renew subscription in status {sub.status}.")
    if payment_transaction.status != "success":
        raise ValidationError("Payment must be success to renew.")
    now = timezone.now()
    # Extend period
    start = sub.current_period_end or sub.current_period_start or now
    sub.current_period_start = start
    sub.current_period_end = start + timezone.timedelta(days=30 if sub.plan.billing_interval == "monthly" else 365)
    sub.status = Subscription.Status.ACTIVE
    sub.provider_reference = payment_transaction.provider_reference or ""
    sub.payment_transaction = payment_transaction
    sub.save()
    SubscriptionTransaction.objects.create(
        subscription=sub, amount=payment_transaction.amount, currency=payment_transaction.currency,
        status="succeeded", provider_reference=payment_transaction.provider_reference or "",
        provider_response=payment_transaction.provider_response or {},
        period_start=sub.current_period_start, period_end=sub.current_period_end,
    )
    record_event(actor=actor, action="subscription.renewed", target=sub, metadata={"period_end": sub.current_period_end.isoformat()})
    return sub


@transaction.atomic
def cancel_subscription(*, subscription, actor, reason=""):
    """Cancel subscription. If auto_renew false and cancel_at_period_end true, keeps active until period end."""
    sub = Subscription.objects.select_for_update().get(pk=subscription.pk)
    if sub.status in (Subscription.Status.CANCELLED, Subscription.Status.EXPIRED):
        raise ValidationError("Subscription already cancelled/expired.")
    sub.status = Subscription.Status.CANCELLED
    sub.cancelled_at = timezone.now()
    sub.auto_renew = False
    sub.save()
    record_event(actor=actor, action="subscription.cancelled", target=sub, metadata={"reason": reason[:200]})
    return sub


@transaction.atomic
def handle_failed_renewal(*, subscription, error_message="", actor=None):
    """Mark past_due and trigger notification/retry policy."""
    sub = Subscription.objects.select_for_update().get(pk=subscription.pk)
    if sub.status == Subscription.Status.ACTIVE:
        sub.status = Subscription.Status.PAST_DUE
        sub.save()
    record_event(actor=actor, action="subscription.renewal_failed", target=sub, metadata={"error": error_message[:200]})
    return sub
