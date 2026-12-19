from decimal import Decimal
from django.db import transaction
from apps.reservations.models import Participant
from apps.submissions.models import Submission
from .models import ReputationProfile


@transaction.atomic
def recompute_reputation(creator):
    """Documented formula: score = 80% approval-rate component + 20% on-time component.
    Null until at least one reviewed (approved/rejected) submission exists."""
    profile, _ = ReputationProfile.objects.get_or_create(creator=creator)
    subs = Submission.objects.filter(creator=creator)
    approved = subs.filter(status=Submission.Status.APPROVED).count()
    rejected = subs.filter(status=Submission.Status.REJECTED).count()
    revisions = subs.filter(status=Submission.Status.REVISION_REQUESTED).count()
    reviewed = approved + rejected
    # On-time: submissions with a deliverable due date received by then
    dated = subs.filter(deliverable__due_date__isnull=False)
    on_time = sum(1 for s in dated.select_related("deliverable") if s.submitted_at <= s.deliverable.due_date)
    on_time_rate = (Decimal(on_time) / Decimal(dated.count()) * Decimal("100")) if dated.count() else None
    if reviewed:
        approval_component = Decimal(approved) / Decimal(reviewed) * Decimal("80")
        on_time_component = (on_time_rate or Decimal("0")) / Decimal("100") * Decimal("20") if on_time_rate is not None else Decimal("10")
        profile.score = min((approval_component + on_time_component).quantize(Decimal("0.01")), Decimal("100.00"))
    else:
        profile.score = None
    profile.approved_submissions = approved
    profile.rejected_submissions = rejected
    profile.revision_requests = revisions
    profile.total_reviews = reviewed
    profile.on_time_rate = on_time_rate.quantize(Decimal("0.01")) if on_time_rate is not None else None
    profile.completed_campaigns = Participant.objects.filter(creator=creator, status__in=[Participant.Status.APPROVED, Participant.Status.COMPLETED]).count()
    profile.save()
    return profile
