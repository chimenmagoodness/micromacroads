"""AI governance and cost controls (Part 6).

Enforces configurable usage limits (AIUsageLimit) before calls and persists every
AI invocation to AIUsageLog for observability. Limits are advisory-guarded:
callers must call check_limits before generating and record_usage after.
"""
from datetime import timedelta
from decimal import Decimal

from django.db import models, transaction
from django.utils import timezone

from . import AIBudgetExceeded, AIRateLimited, AIInputTooLarge
from .models import AIUsageLog, AIUsageLimit


def _resolve_organization_id(user):
    """A brand user's organization is their brand; creators/platform users have none here."""
    if user is None:
        return None
    if getattr(user, "role", "") == "brand":
        from apps.brands.models import BrandProfile
        bp = BrandProfile.objects.filter(user=user).first()
        return str(bp.pk) if bp else None
    return None


def _applicable_limits(feature, organization_id):
    """Return AIUsageLimit rows that apply to (feature, organization_id).

    Platform-wide limits (scope=platform, organization=None) apply to everyone.
    Organization limits apply only to that organization. Empty feature matches all.
    """
    qs = AIUsageLimit.objects.all()
    if organization_id:
        qs = qs.filter(models.Q(scope=AIUsageLimit.Scope.PLATFORM, organization__isnull=True) | models.Q(organization_id=organization_id))
    else:
        qs = qs.filter(scope=AIUsageLimit.Scope.PLATFORM, organization__isnull=True)
    return qs.filter(models.Q(feature="") | models.Q(feature=feature))


def check_limits(*, feature, user=None, organization_id=None):
    """Enforce AIUsageLimit. Raises AIRateLimited / AIBudgetExceeded if exceeded."""
    if organization_id is None and user is not None:
        organization_id = _resolve_organization_id(user)

    now = timezone.now()
    today = now.date()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    # Build call count and cost filters for today / this month.
    for limit in _applicable_limits(feature, organization_id):
        log_qs = AIUsageLog.objects.filter(feature=feature)
        if organization_id:
            log_qs = log_qs.filter(organization_id=organization_id)
        else:
            log_qs = log_qs.filter(organization__isnull=True)

        daily_calls = log_qs.filter(created_at__date=today).count()
        if limit.daily_calls_limit and daily_calls >= limit.daily_calls_limit:
            raise AIRateLimited(f"AI daily call limit ({limit.daily_calls_limit}) reached for feature '{feature}'.")

        if limit.monthly_cost_limit_usd:
            month_cost = log_qs.filter(created_at__gte=month_start).aggregate(
                total=models.Sum("estimated_cost_usd")
            )["total"] or Decimal("0")
            if month_cost >= limit.monthly_cost_limit_usd:
                raise AIBudgetExceeded(f"AI monthly cost budget ({limit.monthly_cost_limit_usd} USD) reached for feature '{feature}'.")


@transaction.atomic
def record_usage(*, feature, provider, model, user=None, organization_id=None,
                 input_tokens=0, output_tokens=0, estimated_cost_usd=Decimal("0"),
                 success=True, error=""):
    """Persist one AI invocation to AIUsageLog."""
    if organization_id is None and user is not None:
        organization_id = _resolve_organization_id(user)
    from django.db import models
    AIUsageLog.objects.create(
        feature=feature,
        provider=provider,
        model=model or "",
        user=user,
        organization_id=organization_id,
        input_tokens=int(input_tokens or 0),
        output_tokens=int(output_tokens or 0),
        estimated_cost_usd=estimated_cost_usd,
        success=bool(success),
        error=str(error)[:1000],
    )
    # Keep the in-memory tracker in sync for callers that read it.
    try:
        from . import AIUsage
        usage = AIUsage(organization_id=organization_id, user_id=str(user.pk) if user else None)
        usage.record(feature, model or "", int(input_tokens or 0), int(output_tokens or 0), float(estimated_cost_usd or 0))
    except Exception:
        pass


def enforced_generate_structured(*, system_prompt, user_prompt, schema, feature="generic",
                                 user=None, organization_id=None, rate_limit=None,
                                 timeout_s=30, max_retries=2):
    """generate_structured with limit enforcement and persistent usage logging."""
    from . import ai_generate_structured, AIInputTooLarge
    check_limits(feature=feature, user=user, organization_id=organization_id)
    try:
        resp = ai_generate_structured(
            system_prompt=system_prompt, user_prompt=user_prompt, schema=schema,
            feature=feature,
            user_id=str(user.pk) if user else None,
            organization_id=organization_id,
            timeout_s=timeout_s, max_retries=max_retries, rate_limit=rate_limit,
        )
        record_usage(
            feature=feature, provider=resp.provider, model=resp.model, user=user,
            organization_id=organization_id, input_tokens=resp.input_tokens,
            output_tokens=resp.output_tokens, estimated_cost_usd=resp.cost_usd,
            success=True,
        )
        return resp
    except (AIRateLimited, AIBudgetExceeded):
        raise
    except AIInputTooLarge:
        record_usage(feature=feature, provider="mock", model="", user=user,
                     organization_id=organization_id, success=False, error="input too large")
        raise
    except Exception as exc:  # provider failure — still log the attempt
        record_usage(feature=feature, provider="unknown", model="", user=user,
                     organization_id=organization_id, success=False, error=str(exc)[:1000])
        raise


def enforced_generate_text(*, system_prompt, user_prompt, feature="generic",
                           user=None, organization_id=None, rate_limit=None,
                           timeout_s=30, max_retries=2):
    """generate_text with limit enforcement and persistent usage logging."""
    from . import ai_generate_text
    check_limits(feature=feature, user=user, organization_id=organization_id)
    try:
        resp = ai_generate_text(
            system_prompt=system_prompt, user_prompt=user_prompt, feature=feature,
            user_id=str(user.pk) if user else None,
            organization_id=organization_id,
            timeout_s=timeout_s, max_retries=max_retries, rate_limit=rate_limit,
        )
        record_usage(
            feature=feature, provider=resp.provider, model=resp.model, user=user,
            organization_id=organization_id, input_tokens=resp.input_tokens,
            output_tokens=resp.output_tokens, estimated_cost_usd=resp.cost_usd,
            success=True,
        )
        return resp
    except (AIRateLimited, AIBudgetExceeded):
        raise
    except AIInputTooLarge:
        record_usage(feature=feature, provider="mock", model="", user=user,
                     organization_id=organization_id, success=False, error="input too large")
        raise
    except Exception as exc:
        record_usage(feature=feature, provider="unknown", model="", user=user,
                     organization_id=organization_id, success=False, error=str(exc)[:1000])
        raise
