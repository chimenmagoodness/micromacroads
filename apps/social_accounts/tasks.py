import logging
from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=2, default_retry_delay=300)
def collect_pending_metrics(self):
    try:
        from apps.social_accounts.services import collect_pending_metrics as run
        return run()
    except Exception as exc:
        logger.warning("collect_pending_metrics failed: %s", exc, exc_info=True)
        try:
            raise self.retry(exc=exc)
        except self.MaxRetriesExceededError:
            return {}
