import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=2, default_retry_delay=300)
def flag_overdue_followups(self):
    """Periodic task: surface CRM leads with past-due follow-ups and notify brand members."""
    try:
        from apps.crm.services import flag_overdue_followups
        return flag_overdue_followups()
    except Exception as exc:
        logger.warning("flag_overdue_followups failed: %s", exc, exc_info=True)
        try:
            raise self.retry(exc=exc)
        except self.MaxRetriesExceededError:
            return {"error": str(exc)}
