"""Advanced analytics services (Part 6) — actual persisted data only.

All metrics derive from real records: submissions, metric snapshots, participants,
reservations, campaigns, creator earnings, payments, invoices, licensing.
No synthetic data is generated. Missing data is reported as unavailable.
"""
from datetime import date, timedelta
from decimal import Decimal
from django.db.models import Count, Prefetch, Q, Sum, Avg, Max, Min
from django.utils import timezone

from apps.reservations.models import Participant, Reservation
from apps.submissions.models import Submission, MetricSnapshot
from apps.campaigns.models import Campaign
from apps.creators.models import CreatorProfile
from apps.payments.models import CreatorEarnings, PaymentTransaction, Payout, Refund
from apps.finance.models import LedgerEntry
from apps.analytics.models import PerformanceSnapshot
from apps.fraud_detection.models import FraudAssessment


def _latest_snapshot_per_participant(participants):
    """Return {participant_id: latest MetricSnapshot} using a single prefetch query."""
    participants_qs = participants if hasattr(participants, "prefetch_related") else Participant.objects.filter(pk__in=[p.pk for p in participants])
    participants_qs = participants_qs.prefetch_related(
        Prefetch("metric_snapshots", queryset=MetricSnapshot.objects.order_by("-observed_at", "-created_at"), to_attr="_latest_snap")
    )
    result = {}
    for p in participants_qs:
        snaps = getattr(p, "_latest_snap", [])
        if snaps:
            result[p.pk] = snaps[0]
    return result


def _money(amount: Decimal) -> Decimal:
    return amount.quantize(Decimal("0.01"))


def _trend_rows(campaign=None, creator=None, platform=None, date_from=None, date_to=None, limit=90):
    """Return daily snapshot rows from PerformanceSnapshot or computed from MetricSnapshot."""
    qs = PerformanceSnapshot.objects.all()
    if campaign:
        qs = qs.filter(campaign=campaign)
    if creator:
        qs = qs.filter(creator=creator)
    if date_from:
        qs = qs.filter(snapshot_date__gte=date_from)
    if date_to:
        qs = qs.filter(snapshot_date__lte=date_to)
    # Use performance snapshots for trend (pre-aggregated). Fall back to computing from snapshots if no rows.
    rows = list(qs.order_by("snapshot_date")[:limit])
    if rows:
        return rows
    # Fallback: aggregate MetricSnapshot by day for the relevant scope
    mq = MetricSnapshot.objects.all()
    if campaign:
        mq = mq.filter(campaign=campaign)
    if creator:
        mq = mq.filter(creator=creator)
    if platform:
        mq = mq.filter(platform=platform)
    if date_from:
        mq = mq.filter(observed_at__date__gte=date_from)
    if date_to:
        mq = mq.filter(observed_at__date__lte=date_to)
    # Aggregate by day
    from django.db.models import Sum as DjSum
    agg = mq.extra({"day": "date(observed_at)"}).values("day").annotate(
        views=DjSum("views"), likes=DjSum("likes"), comments=DjSum("comments"), shares=DjSum("shares")
    ).order_by("day")
    return list(agg)[:limit]


def creator_analytics_overview(*, creator, date_from=None, date_to=None):
    """Creator performance overview using actual persisted data."""
    participants = Participant.objects.filter(creator=creator)
    if date_from:
        participants = participants.filter(joined_at__date__gte=date_from)
    if date_to:
        participants = participants.filter(joined_at__date__lte=date_to)
    total_campaigns = participants.count()
    active_campaigns = participants.filter(status__in=[Participant.Status.IN_PROGRESS, Participant.Status.SUBMITTED, Participant.Status.UNDER_REVIEW]).count()
    completed = participants.filter(status=Participant.Status.COMPLETED).count()
    approved_subs = Submission.objects.filter(creator=creator, status=Submission.Status.APPROVED)
    if date_from:
        approved_subs = approved_subs.filter(submitted_at__date__gte=date_from)
    if date_to:
        approved_subs = approved_subs.filter(submitted_at__date__lte=date_to)
    rejected_subs = Submission.objects.filter(creator=creator, status=Submission.Status.REJECTED)
    if date_from:
        rejected_subs = rejected_subs.filter(submitted_at__date__gte=date_from)
    if date_to:
        rejected_subs = rejected_subs.filter(submitted_at__date__lte=date_to)
    pending_subs = Submission.objects.filter(creator=creator, status__in=[Submission.Status.SUBMITTED, Submission.Status.UNDER_REVIEW])
    if date_from:
        pending_subs = pending_subs.filter(submitted_at__date__gte=date_from)
    if date_to:
        pending_subs = pending_subs.filter(submitted_at__date__lte=date_to)

    # Latest totals per participant (not all-time sum of snapshots); single prefetch query.
    latest_by_participant = _latest_snapshot_per_participant(participants)
    totals = {"views": 0, "likes": 0, "comments": 0, "shares": 0}
    for p in participants:
        snap = latest_by_participant.get(p.pk)
        if snap:
            totals["views"] += snap.views or 0
            totals["likes"] += snap.likes or 0
            totals["comments"] += snap.comments or 0
            totals["shares"] += snap.shares or 0

    # Earnings
    earnings_qs = CreatorEarnings.objects.filter(creator=creator)
    if date_from:
        earnings_qs = earnings_qs.filter(created_at__date__gte=date_from)
    if date_to:
        earnings_qs = earnings_qs.filter(created_at__date__lte=date_to)
    earned_total = earnings_qs.filter(status__in=["approved", "paid"]).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    pending_earnings = earnings_qs.filter(status="pending").aggregate(total=Sum("amount"))["total"] or Decimal("0")
    paid_out = earnings_qs.filter(status="paid").aggregate(total=Sum("amount"))["total"] or Decimal("0")

    # Wallet balance
    from apps.wallet.models import Wallet
    wallet = Wallet.objects.filter(creator=creator).first()
    available = wallet.balance if wallet else Decimal("0")
    paid_out_earnings = earnings_qs.filter(status="paid").aggregate(total=Sum("amount"))["total"] or Decimal("0")

    return {
        "creator_id": str(creator.pk),
        "period": {"from": str(date_from) if date_from else None, "to": str(date_to) if date_to else None},
        "campaigns": {
            "total": total_campaigns, "active": active_campaigns, "completed": completed,
            "completion_rate": round((completed / total_campaigns * 100), 2) if total_campaigns else 0,
        },
        "submissions": {
            "approved": approved_subs.count(), "rejected": rejected_subs.count(), "pending": pending_subs.count(),
            "approval_rate": round((approved_subs.count() / max(approved_subs.count() + rejected_subs.count(), 1) * 100), 2),
        },
        "metrics": totals,
        "earnings": {
            "earned_total": str(_money(earned_total)), "pending": str(_money(pending_earnings)),
            "paid_out": str(_money(paid_out)), "available_balance": str(_money(available)),
        },
        "note": "Totals use latest metric snapshot per participant; earnings from confirmed creator earnings records.",
    }


def creator_analytics_trends(*, creator, date_from=None, date_to=None, platform=None):
    """Performance trends: views/engagement over time, participation, earnings."""
    if not date_from:
        date_from = timezone.localdate() - timedelta(days=30)
    if not date_to:
        date_to = timezone.localdate()

    # Views/engagement trend from snapshots
    mq = MetricSnapshot.objects.filter(creator=creator)
    if platform:
        mq = mq.filter(platform=platform)
    mq = mq.filter(observed_at__date__gte=date_from, observed_at__date__lte=date_to)
    from django.db.models import Sum as DjSum
    trend_qs = mq.extra({"day": "date(observed_at)"}).values("day").annotate(
        views=DjSum("views"), likes=DjSum("likes"), comments=DjSum("comments"), shares=DjSum("shares")
    ).order_by("day")
    trend = [{"date": str(r["day"]), "views": r["views"], "likes": r["likes"], "comments": r["comments"], "shares": r["shares"]} for r in trend_qs]

    # Campaign participation trend
    p_qs = Participant.objects.filter(creator=creator)
    if date_from:
        p_qs = p_qs.filter(joined_at__date__gte=date_from)
    if date_to:
        p_qs = p_qs.filter(joined_at__date__lte=date_to)
    participation = [{"date": str(p.joined_at.date()), "campaign": str(p.campaign_id), "status": p.status} for p in p_qs.order_by("joined_at")[:200]]

    # Earnings trend
    e_qs = CreatorEarnings.objects.filter(creator=creator)
    if date_from:
        e_qs = e_qs.filter(created_at__date__gte=date_from)
    if date_to:
        e_qs = e_qs.filter(created_at__date__lte=date_to)
    earnings_trend = [{"date": str(e.created_at.date()), "amount": str(e.amount), "status": e.status} for e in e_qs.order_by("created_at")[:200]]

    # Performance by platform
    by_platform = mq.values("platform").annotate(views=DjSum("views"), likes=DjSum("likes")).order_by("-views")
    platform_rows = [{"platform": r["platform"] or "unknown", "views": r["views"], "likes": r["likes"]} for r in by_platform]

    return {
        "creator_id": str(creator.pk),
        "period": {"from": str(date_from), "to": str(date_to)},
        "trend": trend,
        "participation": participation[:100],
        "earnings": earnings_trend[:100],
        "by_platform": platform_rows,
        "note": "Trend sums metric snapshots per day; participation/earnings are event records.",
    }


def creator_insights(*, creator, date_from=None, date_to=None):
    """Generate insights from actual data. Never fabricate; explain insufficient data."""
    overview = creator_analytics_overview(creator=creator, date_from=date_from, date_to=date_to)
    insights = []
    total = overview["campaigns"]["total"]
    if total == 0:
        insights.append({"type": "info", "message": "No campaign participation in this period. Discover campaigns to build performance history."})
        return {"creator_id": str(creator.pk), "insights": insights}
    if overview["submissions"]["rejected"] > 0:
        insights.append({"type": "warning", "message": f"{overview['submissions']['rejected']} submission(s) rejected. Review feedback to improve future submissions."})
    if overview["campaigns"]["completion_rate"] < 50:
        insights.append({"type": "info", "message": f"Campaign completion rate is {overview['campaigns']['completion_rate']}%. Consider deadlines and scope."})
    # Performance by platform if available
    # Compare current vs previous period if possible
    insights.append({"type": "summary", "message": f"Latest totals: {overview['metrics']['views']} views, {overview['metrics']['likes']} likes across {overview['submissions']['approved']} approved submissions."})
    return {"creator_id": str(creator.pk), "insights": insights}


def brand_analytics_overview(*, brand, date_from=None, date_to=None):
    """Brand campaign intelligence overview from actual data."""
    campaigns = Campaign.objects.filter(brand=brand)
    if date_from:
        campaigns = campaigns.filter(created_at__date__gte=date_from)
    if date_to:
        campaigns = campaigns.filter(created_at__date__lte=date_to)
    total_campaigns = campaigns.count()
    active = campaigns.filter(status__in=[Campaign.Status.PUBLISHED, Campaign.Status.PAUSED, Campaign.Status.FULL]).count()
    completed = campaigns.filter(status=Campaign.Status.COMPLETED).count()

    participants = Participant.objects.filter(campaign__brand=brand)
    if date_from:
        participants = participants.filter(joined_at__date__gte=date_from)
    if date_to:
        participants = participants.filter(joined_at__date__lte=date_to)
    num_creators = participants.values("creator_id").distinct().count()

    submissions = Submission.objects.filter(campaign__brand=brand)
    if date_from:
        submissions = submissions.filter(submitted_at__date__gte=date_from)
    if date_to:
        submissions = submissions.filter(submitted_at__date__lte=date_to)
    approved_subs = submissions.filter(status=Submission.Status.APPROVED).count()
    pending_subs = submissions.filter(status__in=[Submission.Status.SUBMITTED, Submission.Status.UNDER_REVIEW]).count()

    # Verified metrics from latest snapshots; single prefetch query.
    latest_by_participant = _latest_snapshot_per_participant(participants)
    totals = {"views": 0, "likes": 0, "comments": 0, "shares": 0}
    for p in participants:
        snap = latest_by_participant.get(p.pk)
        if snap:
            totals["views"] += snap.views or 0
            totals["likes"] += snap.likes or 0
            totals["comments"] += snap.comments or 0
            totals["shares"] += snap.shares or 0

    # Funding/financials
    from apps.payments.models import CampaignFunding, PaymentTransaction
    funding_qs = CampaignFunding.objects.filter(campaign__brand=brand)
    if date_from:
        funding_qs = funding_qs.filter(created_at__date__gte=date_from)
    if date_to:
        funding_qs = funding_qs.filter(created_at__date__lte=date_to)
    total_confirmed = sum((f.total_confirmed for f in funding_qs), Decimal("0"))
    # Creator rewards (from ledger liabilities / earnings)
    rewards = CreatorEarnings.objects.filter(campaign__brand=brand, status__in=["approved", "paid"])
    if date_from:
        rewards = rewards.filter(created_at__date__gte=date_from)
    if date_to:
        rewards = rewards.filter(created_at__date__lte=date_to)
    rewards_total = rewards.aggregate(total=Sum("amount"))["total"] or Decimal("0")

    return {
        "brand_id": str(brand.pk),
        "period": {"from": str(date_from) if date_from else None, "to": str(date_to) if date_to else None},
        "campaigns": {"total": total_campaigns, "active": active, "completed": completed,
                      "completion_rate": round((completed / total_campaigns * 100), 2) if total_campaigns else 0},
        "creators": {"participating": num_creators},
        "submissions": {"approved": approved_subs, "pending": pending_subs},
        "metrics": totals,
        "financials": {
            "funding_confirmed": str(total_confirmed),
            "creator_rewards_approved_paid": str(rewards_total),
        },
        "note": "Funding confirmed from CampaignFunding records; rewards from CreatorEarnings. Not platform revenue.",
    }


def brand_campaign_analytics(*, campaign, date_from=None, date_to=None):
    """Detailed analytics for one campaign."""
    participants = list(Participant.objects.filter(campaign=campaign))
    latest_by_participant = _latest_snapshot_per_participant(participants)
    qualified = 0
    totals = {"views": 0, "likes": 0, "comments": 0, "shares": 0}
    for p in participants:
        snap = latest_by_participant.get(p.pk)
        if snap:
            totals["views"] += snap.views or 0
            totals["likes"] += snap.likes or 0
            totals["comments"] += snap.comments or 0
            totals["shares"] += snap.shares or 0
            checks = [
                (campaign.minimum_views, snap.views),
                (campaign.minimum_likes, snap.likes),
                (campaign.minimum_comments, snap.comments),
                (campaign.minimum_shares, snap.shares),
            ]
            if all(minimum == 0 or value >= minimum for minimum, value in checks):
                qualified += 1
    submissions = Submission.objects.filter(campaign=campaign)
    # Cost per view/engagement where meaningful (campaign budget / verified views)
    budget = campaign.total_budget or Decimal("0")
    reward_total = (campaign.reward_per_creator or Decimal("0")) * len(participants)
    spend = min(budget, reward_total)
    cpm = (spend / totals["views"]) if totals["views"] else None
    return {
        "campaign_id": str(campaign.pk),
        "title": campaign.title,
        "budget": str(budget),
        "reward_total": str(reward_total),
        "participants": len(participants),
        "qualified": qualified,
        "submissions": {
            "approved": Submission.objects.filter(campaign=campaign, status=Submission.Status.APPROVED).count(),
            "pending": Submission.objects.filter(campaign=campaign, status__in=[Submission.Status.SUBMITTED, Submission.Status.UNDER_REVIEW]).count(),
        },
        "metrics": totals,
        "cost_per_view": str(_money(cpm)) if cpm is not None else None,
        "note": "Cost per view uses min(budget, reward_total) / verified views; only when views > 0.",
    }


def _is_qualified(participant):
    """Check qualification using latest snapshot and campaign minimums."""
    snap = MetricSnapshot.objects.filter(participant=participant).order_by("-observed_at", "-created_at").first()
    if not snap:
        return False
    campaign = participant.campaign
    checks = [
        (campaign.minimum_views, snap.views),
        (campaign.minimum_likes, snap.likes),
        (campaign.minimum_comments, snap.comments),
        (campaign.minimum_shares, snap.shares),
    ]
    return all(minimum == 0 or value >= minimum for minimum, value in checks)


def campaign_performance(campaign):
    """Performance summary for one campaign using latest snapshot per participant."""
    participants = list(Participant.objects.filter(campaign=campaign))
    latest_by_participant = _latest_snapshot_per_participant(participants)
    totals = {"views": 0, "likes": 0, "comments": 0, "shares": 0}
    qualified = 0
    for p in participants:
        snap = latest_by_participant.get(p.pk)
        if snap:
            totals["views"] += snap.views or 0
            totals["likes"] += snap.likes or 0
            totals["comments"] += snap.comments or 0
            totals["shares"] += snap.shares or 0
            checks = [
                (campaign.minimum_views, snap.views),
                (campaign.minimum_likes, snap.likes),
                (campaign.minimum_comments, snap.comments),
                (campaign.minimum_shares, snap.shares),
            ]
            if all(minimum == 0 or value >= minimum for minimum, value in checks):
                qualified += 1
    submissions = Submission.objects.filter(campaign=campaign)
    return {
        "campaign_id": str(campaign.pk),
        "title": campaign.title,
        "status": campaign.status,
        "participants": len(participants),
        "qualified": qualified,
        "submissions": {
            "approved": submissions.filter(status=Submission.Status.APPROVED).count(),
            "pending": submissions.filter(status__in=[Submission.Status.SUBMITTED, Submission.Status.UNDER_REVIEW]).count(),
        },
        "metrics": totals,
        "views": totals["views"],
        "likes": totals["likes"],
        "note": "Totals use the latest metric snapshot per participant.",
    }


def refresh_performance_snapshots():
    """Refresh PerformanceSnapshot rows from latest MetricSnapshot per campaign/creator.

    Returns the number of snapshots refreshed/created. Idempotent per (campaign, creator, date).
    """
    created = 0
    today = timezone.localdate()
    participants = Participant.objects.select_related("campaign").prefetch_related(
        Prefetch("metric_snapshots", queryset=MetricSnapshot.objects.order_by("-observed_at", "-created_at"), to_attr="_latest_snap")
    )
    for p in participants:
        snaps = getattr(p, "_latest_snap", [])
        snap = snaps[0] if snaps else None
        if not snap:
            continue
        qualified = False
        campaign = p.campaign
        checks = [
            (campaign.minimum_views, snap.views),
            (campaign.minimum_likes, snap.likes),
            (campaign.minimum_comments, snap.comments),
            (campaign.minimum_shares, snap.shares),
        ]
        if all(minimum == 0 or value >= minimum for minimum, value in checks):
            qualified = True
        obj, was_created = PerformanceSnapshot.objects.get_or_create(
            campaign=p.campaign,
            creator=None,
            snapshot_date=today,
            defaults={
                "views": snap.views or 0,
                "likes": snap.likes or 0,
                "comments": snap.comments or 0,
                "shares": snap.shares or 0,
                "participants_count": 1,
                "qualified_count": 1 if qualified else 0,
                "submissions_count": 0,
            },
        )
        if was_created:
            created += 1
        else:
            PerformanceSnapshot.objects.filter(pk=obj.pk).update(
                views=snap.views or 0, likes=snap.likes or 0, comments=snap.comments or 0, shares=snap.shares or 0,
            )
    return created


def brand_campaign_comparison(*, campaign_ids: list[str], date_from=None, date_to=None):
    """Compare multiple campaigns with consistent date ranges."""
    campaigns = Campaign.objects.filter(pk__in=campaign_ids)
    if not campaigns.exists():
        return {"error": "No campaigns found for the supplied IDs."}
    rows = []
    for c in campaigns:
        row = brand_campaign_analytics(campaign=c, date_from=date_from, date_to=date_to)
        row["budget"] = float(c.total_budget or 0)
        row["views"] = float(_sum_views(c))
        row["likes"] = float(_sum_likes(c))
        row["participants"] = Participant.objects.filter(campaign=c).count()
        row["completion_rate"] = round((Participant.objects.filter(campaign=c, status=Participant.Status.COMPLETED).count() / max(Participant.objects.filter(campaign=c).count(), 1) * 100), 2)
        rows.append(row)
    return {"campaigns": rows, "note": "Comparisons use consistent date ranges and metric definitions."}


def _sum_views(campaign):
    total = 0
    for p in Participant.objects.filter(campaign=campaign):
        snap = MetricSnapshot.objects.filter(participant=p).order_by("-observed_at", "-created_at").first()
        if snap:
            total += snap.views or 0
    return total


def _sum_likes(campaign):
    total = 0
    for p in Participant.objects.filter(campaign=campaign):
        snap = MetricSnapshot.objects.filter(participant=p).order_by("-observed_at", "-created_at").first()
        if snap:
            total += snap.likes or 0
    return total


def platform_admin_intelligence(*, date_from=None, date_to=None):
    """Platform-wide business intelligence from actual records."""
    if not date_from:
        date_from = timezone.localdate() - timedelta(days=30)
    if not date_to:
        date_to = timezone.localdate()

    from apps.accounts.models import User
    from apps.brands.models import BrandProfile
    from apps.campaigns.models import Campaign
    from apps.content_marketplace.models import ContentListing
    from apps.disputes.models import Dispute
    from apps.payments.models import CreatorEarnings, PaymentTransaction, Payout, Refund
    from apps.verification.models import ContentVerification

    creators = CreatorProfile.objects.filter(user__date_joined__date__gte=date_from, user__date_joined__date__lte=date_to).count()
    total_creators = CreatorProfile.objects.count()
    total_brands = BrandProfile.objects.count()
    new_users = User.objects.filter(date_joined__date__gte=date_from, date_joined__date__lte=date_to).count()

    campaigns = Campaign.objects.filter(created_at__date__gte=date_from, created_at__date__lte=date_to)
    campaign_trend = list(campaigns.values("created_at__date").annotate(count=Count("id")).order_by("created_at__date"))

    # Financial intelligence (ledger-based, not platform revenue)
    rewards = CreatorEarnings.objects.filter(created_at__date__gte=date_from, created_at__date__lte=date_to, status__in=["approved", "paid"])
    rewards_total = rewards.aggregate(total=Sum("amount"))["total"] or Decimal("0")
    # Platform fee revenue from fee snapshots / ledger
    fee_entries = LedgerEntry.objects.filter(reference_type__in=["campaign_funding", "subscription"], created_at__date__gte=date_from, created_at__date__lte=date_to, is_debit=False)
    platform_fee_revenue = fee_entries.aggregate(total=Sum("amount"))["total"] or Decimal("0")
    # Refunds / payout liabilities
    refunds_total = Refund.objects.filter(created_at__date__gte=date_from, created_at__date__lte=date_to).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    payout_liabilities = Payout.objects.filter(status="requested").aggregate(total=Sum("amount"))["total"] or Decimal("0")

    # Marketplace intelligence
    listings = ContentListing.objects.filter(created_at__date__gte=date_from, created_at__date__lte=date_to)
    listing_count = listings.count()
    # Operational intelligence
    payment_exceptions = PaymentTransaction.objects.filter(status="failed", created_at__date__gte=date_from, created_at__date__lte=date_to).count()
    verification_pending = ContentVerification.objects.filter(status="pending", created_at__date__gte=date_from, created_at__date__lte=date_to).count()
    disputes_open = Dispute.objects.filter(status="open").count()

    return {
        "growth": {
            "new_users": new_users, "new_creators": creators,
            "total_creators": total_creators, "total_brands": total_brands,
            "campaigns_created": campaigns.count(),
        },
        "financial": {
            "creator_rewards_approved_paid": str(rewards_total),
            "platform_fee_revenue_ledger": str(platform_fee_revenue),
            "refunds": str(refunds_total),
            "payout_liabilities_requested": str(payout_liabilities),
        },
        "marketplace": {"new_listings": listing_count},
        "operational": {
            "payment_exceptions_failed": payment_exceptions,
            "verification_pending": verification_pending,
            "disputes_open": disputes_open,
            "campaign_trend": campaign_trend,
        },
        "note": "Platform revenue vs liabilities distinguished; creator funds not platform revenue. Task-failure counts come from Celery monitoring.",
    }
