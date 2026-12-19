import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=2, default_retry_delay=300)
def recompute_all_reputations(self):
    """Recompute reputation profiles for all creators with reviewed submissions.

    Idempotent and safe to run on a schedule; only creators whose submissions
    have been reviewed get a score, per the documented formula.
    """
    try:
        from apps.reputation.services import recompute_reputation
        from apps.creators.models import CreatorProfile

        updated = 0
        for creator in CreatorProfile.objects.all():
            recompute_reputation(creator)
            updated += 1
        return {"updated": updated}
    except Exception as exc:
        logger.warning("recompute_all_reputations failed: %s", exc, exc_info=True)
        try:
            raise self.retry(exc=exc)
        except self.MaxRetriesExceededError:
            return {"error": str(exc)}
