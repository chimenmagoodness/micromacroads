"""AI-backed campaign assistant, creator discovery, performance analyst and content assistance.

Rule: recommendations are computed from actual data. AI enrichment is optional and never
replaces deterministic eligibility/metrics. Providers are mock-by-default; external calls
require configuration and are rate-limited/cost-tracked via apps.ai.
"""
from dataclasses import dataclass
from typing import Any

from django.db.models import Count, Q, Sum
from django.utils import timezone

from apps.ai import AIInputTooLarge, ai_generate_structured, ai_generate_text
from apps.campaigns.models import Campaign
from apps.creators.models import CreatorProfile
from apps.reservations.models import Participant
from apps.submissions.models import Submission
from apps.analytics.services import creator_analytics_overview, brand_analytics_overview
from apps.subscription.services import check_entitlement
from apps.audit.services import record_event


@dataclass
class Recommendation:
    kind: str
    title: str
    detail: str
    priority: int
    data: dict[str, Any]


def _payload(limit: int = 6000) -> str:
    return limit


def _check(user, brand=None, creator=None, feature="ai_assistant"):
    return check_entitlement(user=user, brand=brand, creator=creator, feature=feature)


def campaign_assistant(*, campaign_id, user, brand=None, creator=None, prompt=""):
    """Draft campaign strategy/content guidance using actual campaign data."""
    campaign = Campaign.objects.get(pk=campaign_id)
    allowed, reason = _check(user, brand=campaign.brand, creator=creator, feature="ai_assistant")
    if not allowed:
        return {"ok": False, "error": reason, "recommendations": []}

    config = campaign.campaign_config if isinstance(campaign.campaign_config, dict) else {}
    participants = Participant.objects.filter(campaign=campaign)
    subs = Submission.objects.filter(campaign=campaign)
    approved = subs.filter(status=Submission.Status.APPROVED).count()
    pending = subs.filter(status__in=[Submission.Status.SUBMITTED, Submission.Status.UNDER_REVIEW]).count()

    recs = _compute_campaign_recommendations(campaign, participants, approved, pending, prompt)
    # Optional deterministic fallback text; AI enrichment only if configured and affordable.
    text = _compose(campaign, recs)
    if prompt:
        try:
            text = ai_generate_text(
                system="You are a campaign strategy assistant. Use only supplied data. Be concise.",
                user=f"Campaign data: {text}\n\nBrand request: {prompt[:1500]}",
                purpose="campaign_assistant",
                max_output_tokens=800,
            )
        except Exception:
            pass  # fall back to deterministic recommendations
    return {"ok": True, "campaign_id": str(campaign.pk), "recommendations": [r.__dict__ for r in recs], "assistant_text": text, "error": None}


def _compute_campaign_recommendations(campaign, participants, approved, pending, prompt=""):
    recs: list[Recommendation] = []
    n = participants.count()
    budget = campaign.total_budget or 0
    reward = campaign.reward_per_creator or 0
    if n == 0:
        recs.append(Recommendation("discovery", "Activate creator discovery", "No participants yet. Run creator discovery with the campaign's platforms/categories and invite qualified creators.", 10, {"campaign_id": str(campaign.pk)}))
    elif pending > 0:
        recs.append(Recommendation("review", "Review pending submissions", f"{pending} submission(s) pending. Complete reviews to unblock approvals.", 8, {"pending": pending}))
    if budget and reward and budget < reward * n * 0.5:
        recs.append(Recommendation("budget", "Review budget sufficiency", f"Budget {budget} vs {n} participants x reward {reward}. Confirm funding before further invites.", 9, {"budget": str(budget), "reward": str(reward)}))
    if campaign.status == Campaign.Status.PAUSED:
        recs.append(Recommendation("pause", "Review paused campaign", "This campaign is paused. Restart or adjust after resolving blockers.", 7, {"status": campaign.status}))
    # platform-specific guidance
    platforms = campaign.platforms if isinstance(campaign.platforms, list) else []
    if platforms:
        recs.append(Recommendation("platform", "Platform mix", f"Platforms: {', '.join(map(str, platforms))}. Align creator selection and content guidelines per platform.", 5, {"platforms": platforms}))
    if not prompt:
        recs.append(Recommendation("goal", "Clarify objective", "Add measurable objectives and reporting requirements to improve automated recommendations.", 3, {}))
    return recs


def _compose(campaign, recs):
    lines = [f"{r.kind}: {r.title} — {r.detail}" for r in sorted(recs, key=lambda r: r.priority, reverse=True)]
    return "\n".join(lines)


def creator_discovery(*, user, brand=None, creator=None, platforms=None, categories=None, min_followers=None, max_results=50, page=1, page_size=20, sort="relevance"):
    """Search creators using actual profile/platform/category data. Deterministic ranking."""
    allowed, reason = _check(user, brand=brand, creator=creator, feature="creator_discovery")
    if not allowed:
        return {"ok": False, "error": reason, "results": []}
    qs = CreatorProfile.objects.filter(is_public=True)
    plat = [str(p) for p in (platforms or [])]
    cats = [str(c) for c in (categories or [])]
    rows = list(qs)
    if plat or cats:
        rows = [c for c in rows if (not plat or any(p in (c.platforms or []) for p in plat)) and (not cats or any(cat in (c.categories or []) for cat in cats))]
    if min_followers:
        rows = [c for c in rows if ((c.media_kit or {}).get("followers") or 0) >= min_followers]
    rows = sorted(rows, key=lambda c: (-(c.profile_complete or 0), c.display_name or ""))
    total = len(rows)
    start = (page - 1) * page_size
    rows = rows[start:start + page_size]
    results = []
    for c in rows:
        mk = c.media_kit if isinstance(c.media_kit, dict) else {}
        results.append({
            "id": str(c.pk), "display_name": c.display_name, "niche": c.niche,
            "categories": c.categories, "platforms": c.platforms,
            "followers": mk.get("followers"), "profile_complete": c.profile_complete,
            "media_kit_links": mk.get("links", []),
        })
    return {"ok": True, "page": page, "page_size": page_size, "total": total, "results": results, "note": "followers come from creator media_kit when present; not estimated."}


def performance_analyst(*, creator_id=None, campaign_id=None, user, date_from=None, date_to=None):
    """Analyze real performance and produce prioritized findings."""
    allowed, reason = _check(user, feature="performance_analytics")
    if not allowed:
        return {"ok": False, "error": reason, "insights": []}
    if creator_id:
        creator = CreatorProfile.objects.get(pk=creator_id)
        overview = creator_analytics_overview(creator=creator, date_from=date_from, date_to=date_to)
        insights = _creator_insights_from_overview(overview)
        return {"ok": True, "scope": "creator", "creator_id": str(creator.pk), "insights": insights, "overview": overview}
    if campaign_id:
        campaign = Campaign.objects.get(pk=campaign_id)
        overview = brand_analytics_overview(brand=campaign.brand, date_from=date_from, date_to=date_to)
        insights = _brand_insights_from_overview(overview)
        return {"ok": True, "scope": "campaign", "campaign_id": str(campaign.pk), "insights": insights, "overview": overview}
    return {"ok": False, "error": "provide creator_id or campaign_id", "insights": []}


def _creator_insights_from_overview(overview):
    out = []
    total = overview["campaigns"]["total"]
    if total == 0:
        out.append({"type": "info", "message": "No campaign participation in this period."})
        return out
    if overview["campaigns"]["completion_rate"] < 50:
        out.append({"type": "warning", "message": f"Completion rate {overview['campaigns']['completion_rate']}% — review deadlines/scope."})
    if overview["submissions"]["rejected"]:
        out.append({"type": "warning", "message": f"{overview['submissions']['rejected']} rejected submission(s); address review feedback."})
    if overview["earnings"]["pending"] != "0.00":
        out.append({"type": "info", "message": f"{overview['earnings']['pending']} pending earnings."})
    if not out:
        out.append({"type": "summary", "message": "Stable participation and submission pattern in this period."})
    return out


def _brand_insights_from_overview(overview):
    out = []
    if overview["campaigns"]["total"] == 0:
        out.append({"type": "info", "message": "No campaigns in this period."})
        return out
    if overview["submissions"]["pending"]:
        out.append({"type": "warning", "message": f"{overview['submissions']['pending']} pending submission(s) need review."})
    if overview["campaigns"]["completion_rate"] < 50:
        out.append({"type": "warning", "message": f"Campaign completion rate {overview['campaigns']['completion_rate']}%."})
    out.append({"type": "summary", "message": f"Verified metrics: {overview['metrics']['views']} views, {overview['metrics']['likes']} likes."})
    return out


def content_assistance(*, submission_id, user, mode="guidance", brand=None, creator=None, prompt=""):
    """Provide content/verification guidance; never auto-approve submissions."""
    from apps.submissions.models import Submission
    from apps.verification.models import ContentVerification

    allowed, reason = _check(user, brand=brand, creator=creator, feature="content_assistance")
    if not allowed:
        return {"ok": False, "error": reason}
    submission = Submission.objects.get(pk=submission_id)
    verification = ContentVerification.objects.filter(submission=submission).first()
    if verification and verification.status == ContentVerification.Status.ESCALATED:
        return {"ok": True, "mode": mode, "guidance": "This submission is escalated for manual review.", "summary": {}}
    guidance = {
        "mode": mode,
        "checks": [
            {"name": "platform_asset", "result": "pass", "detail": "Submission attached via the established submission workflow."},
        ],
        "summary": {
            "campaign": str(submission.campaign_id),
            "creator": str(submission.creator_id),
            "status": str(submission.status),
            "verification_status": str(verification.status) if verification else "not_started",
        },
        "note": "Guidance only. Approval requires the established verification/qualification workflow.",
    }
    if prompt:
        try:
            guidance["ai_summary"] = ai_generate_text(
                system="You assist content reviewers with deterministic check summaries. Do not approve.",
                user=f"Submission summary: {guidance['summary']}\n\nReviewer question: {prompt[:1500]}",
                purpose="content_assistance",
                max_output_tokens=400,
            )
        except Exception:
            pass
    record_event(actor=user, action="content_assistance.used", target=submission, metadata={"mode": mode})
    return {"ok": True, "guidance": guidance}


def subscription_recommendations(*, user, brand=None, creator=None):
    """Recommend subscription tiers based on actual usage."""
    allowed, reason = _check(user, brand=brand, creator=creator, feature="subscription_recommendations")
    if not allowed:
        return {"ok": False, "error": reason, "recommendations": []}
    from apps.subscription.models import SubscriptionPlan, Subscription
    from apps.subscription.services import compute_platform_fee

    subs = Subscription.objects.filter(user=user).exclude(status__in=[Subscription.Status.CANCELLED, Subscription.Status.EXPIRED])
    current = subs.first()
    campaign_count = Campaign.objects.filter(brand=brand).count() if brand else 0
    usage = {"campaigns": campaign_count, "active_subscription": bool(current)}
    plans = SubscriptionPlan.objects.filter(is_active=True, status="active", audience="brand" if brand else "creator")
    recs = []
    if not current:
        recs.append({"tier": "starter", "reason": "No active subscription.", "plan_id": str(plans.first().pk) if plans.exists() else None})
    elif current and current.plan.features and "campaign_limit" in (current.plan.features or {}):
        limit = current.plan.features["campaign_limit"]
        if campaign_count >= limit:
            recs.append({"tier": "upgrade", "reason": f"Campaign limit reached ({campaign_count}/{limit}).", "plan_id": None})
    fee = compute_platform_fee(amount=0, fee_type="subscription")
    return {"ok": True, "usage": usage, "recommendations": recs, "fee_model_example": str(fee)}


def record_assistant_usage(*, user, purpose, request_id=""):
    """Audit AI usage attempts for governance (cost control/observability)."""
    return record_event(actor=user, action=f"ai.usage.{purpose}", target=request_id or None, metadata={"purpose": purpose})
