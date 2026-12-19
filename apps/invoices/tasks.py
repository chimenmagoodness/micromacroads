import logging
from celery import shared_task
logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=2, default_retry_delay=120)
def update_overdue_invoices(self):
    try:
        from apps.invoices.services import update_overdue_invoices as run
        return run()
    except Exception as exc:
        logger.warning("update_overdue_invoices failed: %s", exc, exc_info=True)
        try:
            raise self.retry(exc=exc)
        except self.MaxRetriesExceededError:
            return 0


@shared_task(bind=True, max_retries=2, default_retry_delay=120)
def send_invoice_reminders(self):
    try:
        from apps.invoices.services import send_due_reminders
        return send_due_reminders()
    except Exception as exc:
        logger.warning("send_invoice_reminders failed: %s", exc, exc_info=True)
        try:
            raise self.retry(exc=exc)
        except self.MaxRetriesExceededError:
            return 0
