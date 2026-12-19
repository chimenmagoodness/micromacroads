import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=2, default_retry_delay=300)
def run_workflow_rules(self):
    """Periodic task: evaluate all due workflow rules and execute their actions."""
    try:
        from apps.workflow.services import evaluate_due_rules
        return evaluate_due_rules()
    except Exception as exc:
        logger.warning("run_workflow_rules failed: %s", exc, exc_info=True)
        try:
            raise self.retry(exc=exc)
        except self.MaxRetriesExceededError:
            return {"error": str(exc)}
