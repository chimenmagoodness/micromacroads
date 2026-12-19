import logging
from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def send_notification_email(self, notification_id):
    from django.conf import settings
    from django.core.mail import send_mail
    from apps.notifications.models import Notification
    try:
        notification = Notification.objects.select_related("recipient").get(pk=notification_id)
    except Notification.DoesNotExist:
        return "missing"
    if notification.email_status == "sent":
        return "already-sent"
    try:
        send_mail(notification.title, notification.body or notification.title, settings.DEFAULT_FROM_EMAIL, [notification.recipient.email], fail_silently=False)
        notification.email_status = "sent"
        notification.email_error = ""
        notification.save(update_fields=["email_status", "email_error"])
        return "sent"
    except Exception as exc:
        notification.email_status = "failed"
        notification.email_error = str(exc)[:500]
        notification.save(update_fields=["email_status", "email_error"])
        logger.warning("Notification email failed %s: %s", notification_id, exc)
        try:
            raise self.retry(exc=exc)
        except self.MaxRetriesExceededError:
            return "failed"
