import json
import logging
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseForbidden
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.shortcuts import get_object_or_404
from apps.payments.models import PaymentTransaction
from apps.payments.services_provider import verify_webhook
from apps.payments import services as payment_services

logger = logging.getLogger(__name__)


@csrf_exempt
@require_POST
def paystack_webhook(request):
    signature = request.headers.get("x-paystack-signature", "")
    tx_reference = request.headers.get("x-paystack-reference", "")
    try:
        body = request.body
        data = json.loads(body.decode() or "{}")
    except Exception:
        return HttpResponseBadRequest("Invalid JSON")
    event = data.get("event", "")
    data_obj = data.get("data", {})
    reference = data_obj.get("reference") or tx_reference or ""
    tx = PaymentTransaction.objects.filter(reference=reference).first()
    if not tx:
        logger.warning("Webhook for unknown transaction reference %s", reference)
        return HttpResponse("ignored", status=200)
    # Idempotency
    if tx.status == PaymentTransaction.Status.SUCCESS:
        return HttpResponse("already-processed", status=200)
    secret_ok = verify_webhook(raw_body=body, signature=signature)
    if not secret_ok:
        logger.warning("Unverified webhook signature for tx %s", reference)
        return HttpResponseForbidden("Invalid signature")
    status_map = {"charge.success": PaymentTransaction.Status.SUCCESS, "charge.failed": PaymentTransaction.Status.FAILED,
                  "refund.processed": PaymentTransaction.Status.REFUNDED}
    new_status = status_map.get(event)
    if new_status == PaymentTransaction.Status.SUCCESS:
        try:
            payment_services.confirm_payment_webhook(tx=tx, provider_reference=data_obj.get("id", ""), provider_response=data_obj)
        except Exception:
            logger.exception("Webhook confirmation failed for tx %s", reference)
            return HttpResponse("error", status=500)
    elif new_status:
        tx.status = new_status
        tx.provider_response = data_obj
        tx.save(update_fields=["status", "provider_response", "updated_at"])
    return HttpResponse("ok", status=200)
