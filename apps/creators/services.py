"""Creator growth services (Part 6): achievement awarding from verified platform events.

Achievements are only awarded from actual persisted records (submissions,
participations, earnings, reputation). Criteria are evaluated deterministically;
no synthetic progress is inferred.
"""
from decimal import Decimal
from django.db import transaction

from apps.creators.models import CreatorAchievement, CreatorAchievementAward
from apps.payments.models import CreatorEarnings
from apps.reputation.models import ReputationProfile
from apps.reservations.models import Participant
from apps.submissions.models import Submission


def _creator_stats(creator):
    return {
        "completed_campaigns": Participant.objects.filter(
            creator=creator, status__in=[Participant.Status.APPROVED, Participant.Status.COMPLETED]
        ).count(),
        "approved_submissions": Submission.objects.filter(creator=creator, status=Submission.Status.APPROVED).count(),
        "rejected_submissions": Submission.objects.filter(creator=creator, status=Submission.Status.REJECTED).count(),
        "total_earnings": str(
            sum((e.amount for e in CreatorEarnings.objects.filter(creator=creator, status="paid")), Decimal("0"))
        ),
    }


@transaction.atomic
def award_achievements_for_creator(creator):
    """Evaluate all active achievement definitions against a creator's real data.

    Returns a list of newly awarded CreatorAchievementAward instances.
    Idempotent: already-awarded achievements are not re-awarded (unique constraint).
    """
    stats = _creator_stats(creator)
    profile = ReputationProfile.objects.filter(creator=creator).first()
    score = profile.score if profile and profile.score is not None else Decimal("0")

    newly_awarded = []
    already = set(
        CreatorAchievementAward.objects.filter(creator=creator).values_list("achievement_id", flat=True)
    )
    for achievement in CreatorAchievement.objects.filter(is_active=True):
        if achievement.pk in already:
            continue
        if _criteria_met(achievement.criteria, stats, score):
            award = CreatorAchievementAward.objects.create(
                achievement=achievement, creator=creator,
                evidence={"stats": stats, "reputation_score": str(score)},
            )
            newly_awarded.append(award)
    return newly_awarded


def _criteria_met(criteria, stats, score):
    if not criteria:
        return False
    ctype = criteria.get("type")
    try:
        count = int(criteria.get("count", 0))
    except (TypeError, ValueError):
        count = 0

    if ctype == "campaign_completion":
        return stats["completed_campaigns"] >= count
    if ctype == "approved_submissions":
        return stats["approved_submissions"] >= count
    if ctype == "rejected_submissions":
        return stats["rejected_submissions"] >= count
    if ctype == "total_earnings":
        amount = criteria.get("amount", "0")
        try:
            threshold = Decimal(str(amount))
        except Exception:
            threshold = Decimal("0")
        earned = Decimal(stats["total_earnings"] or "0")
        return earned >= threshold
    if ctype == "reputation_score":
        minimum = criteria.get("min", 0)
        try:
            return score >= Decimal(str(minimum))
        except Exception:
            return False
    return False
