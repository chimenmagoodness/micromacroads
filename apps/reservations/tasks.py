import logging
from celery import shared_task
logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def expire_temporary_reservations(self):
    try:
        from apps.reservations.services import expire_reservations
        return expire_reservations()
    except Exception as exc:
        logger.warning("expire_temporary_reservations failed: %s", exc, exc_info=True)
        try:
            raise self.retry(exc=exc)
        except self.MaxRetriesExceededError:
            return 0
