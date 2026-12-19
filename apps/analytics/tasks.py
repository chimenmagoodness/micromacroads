import logging
from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=2, default_retry_delay=300)
def refresh_performance_snapshots(self):
    try:
        from apps.analytics.services import refresh_performance_snapshots as run
        return run()
    except Exception as exc:
        logger.warning("refresh_performance_snapshots failed: %s", exc, exc_info=True)
        try:
            raise self.retry(exc=exc)
        except self.MaxRetriesExceededError:
            return 0
