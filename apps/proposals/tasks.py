import logging
from celery import shared_task
logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=2, default_retry_delay=120)
def expire_proposals(self):
    try:
        from apps.proposals.services import expire_proposals as run
        return run()
    except Exception as exc:
        logger.warning("expire_proposals failed: %s", exc, exc_info=True)
        try:
            raise self.retry(exc=exc)
        except self.MaxRetriesExceededError:
            return 0
