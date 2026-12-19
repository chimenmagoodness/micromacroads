import logging
from django.utils import timezone
from apps.audit.services import record_event
from apps.submissions import services as submission_services
from apps.submissions.models import Submission
from .providers import collect_metrics

logger = logging.getLogger(__name__)


def collect_for_submission(submission, provider=None):
    """Collect one snapshot for a submission via the configured provider.

    Returns (snapshot_or_None, result_dict). Unavailable results never create
    fabricated numbers; the reason is returned (and available=False is logged).
    """
    result = collect_metrics(url=submission.url, platform=submission.platform or submission.deliverable.platform, provider=provider)
    if not result["available"]:
        logger.info("Metric collection unavailable for submission %s (%s): %s", submission.pk, result.get("collection_method"), result.get("reason"))
        return None, result
    # Dedupe: skip if an identical provider snapshot exists in the last hour.
    recent = submission.metric_snapshots.filter(source=result["source"], collection_method=result["collection_method"], observed_at__gte=timezone.now() - timezone.timedelta(hours=1), views=result["views"], likes=result["likes"]).exists()
    if recent:
        result["duplicate"] = True
        return None, result
    snapshot = submission_services.record_metric_snapshot(
        participant=submission.participant, actor=None, submission=submission,
        views=result["views"], likes=result["likes"], comments=result["comments"], shares=result["shares"],
        platform=submission.platform, external_content_reference=submission.url,
        source=result["source"], verification_status=result["verification_status"], collection_method=result["collection_method"],
    )
    record_event(actor=None, action="metric_snapshot.collected", target=snapshot, metadata={"provider": result["collection_method"]})
    return snapshot, result


def collect_pending_metrics(provider=None, limit=100):
    qs = Submission.objects.filter(status__in=["submitted", "under_review", "approved"], url__gt="").select_related("participant", "campaign", "creator", "deliverable")[:limit]
    collected = unavailable = duplicates = 0
    for submission in qs:
        try:
            snap, result = collect_for_submission(submission, provider=provider)
            if snap:
                collected += 1
            elif result.get("duplicate"):
                duplicates += 1
            else:
                unavailable += 1
        except Exception:
            logger.warning("Metric collection failed for submission %s", submission.pk, exc_info=True)
            unavailable += 1
    return {"collected": collected, "unavailable": unavailable, "duplicates": duplicates}
