from decimal import Decimal
import datetime
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from apps.audit.services import record_event
from apps.brands.permissions import require_brand_permission
from apps.notifications.services import notify_brand_members
from .models import Invoice, InvoiceLineItem, InvoiceReminder, ManualPaymentRecord


def _perm(actor, brand):
    if actor is None:
        return  # system-triggered (webhook/scheduled task)
    if not (actor.is_superuser or actor.role == "admin"):
        require_brand_permission(actor, brand, "finance")


@transaction.atomic
def create_invoice(*, brand, actor, invoice_data, line_items=None):
    _perm(actor, brand)
    invoice_data.pop("brand", None); invoice_data.pop("status", None); invoice_data.pop("invoice_number", None)
    currency = invoice_data.get("currency", "NGN")
    invoice = Invoice.objects.create(brand=brand, created_by=actor, **invoice_data)
    for li in (line_items or []):
        li = dict(li)
        li_currency = li.pop("currency", None)
        if li_currency and li_currency != currency:
            raise ValidationError("Line-item currency must match invoice currency.")
        InvoiceLineItem.objects.create(invoice=invoice, currency=currency, **li)
    record_event(actor=actor, action="invoice.created", target=invoice)
    return invoice


@transaction.atomic
def issue_invoice(*, invoice, actor):
    _perm(actor, invoice.brand)
    if invoice.status != Invoice.Status.DRAFT:
        raise ValidationError("Only draft invoices can be issued.")
    if invoice.subtotal <= 0:
        raise ValidationError("Invoice needs line items with a positive total before issuing.")
    invoice.status = Invoice.Status.ISSUED
    invoice.save(update_fields=["status", "updated_at"])
    record_event(actor=actor, action="invoice.issued", target=invoice)
    notify_brand_members(invoice.brand, title=f"Invoice {invoice.invoice_number} issued", body=f"Total {invoice.currency} {invoice.total}; outstanding {invoice.outstanding_balance}.", notification_type="invoice", related=invoice, permission="finance")
    return invoice


@transaction.atomic
def record_manual_payment(*, invoice, actor, amount, currency=None, reference="", note=""):
    _perm(actor, invoice.brand)
    if actor is not None and actor.suspended_at:
        raise PermissionDenied("Suspended accounts cannot record payments.")
    amount = Decimal(str(amount))
    if amount <= 0:
        raise ValidationError("Payment amount must be positive.")
    currency = currency or invoice.currency
    if currency != invoice.currency:
        raise ValidationError("Payment currency must match invoice currency.")
    if invoice.status in (Invoice.Status.VOID, Invoice.Status.CANCELLED, Invoice.Status.PAID):
        raise ValidationError("This invoice cannot receive manual payments in its current state.")
    record = ManualPaymentRecord.objects.create(invoice=invoice, amount=amount, currency=currency, recorded_by=actor, reference=reference, note=note, is_provider_confirmed=False)
    # Refresh computed properties after insert
    invoice.refresh_from_db()
    if invoice.outstanding_balance == 0 and invoice.total > 0:
        invoice.status = Invoice.Status.PAID
    elif invoice.amount_paid > 0:
        invoice.status = Invoice.Status.PARTIALLY_PAID
    invoice.save(update_fields=["status", "updated_at"])
    record_event(actor=actor, action="invoice.manual_payment_recorded", target=invoice, metadata={"amount": str(amount), "currency": currency, "record_id": str(record.pk), "provider_confirmed": False})
    return record


def update_overdue_invoices(today=None):
    today = today or timezone.localdate()
    qs = Invoice.objects.filter(status__in=[Invoice.Status.ISSUED, Invoice.Status.PARTIALLY_PAID], due_date__isnull=False, due_date__lt=today)
    return qs.update(status=Invoice.Status.OVERDUE, updated_at=timezone.now())


@transaction.atomic
def send_invoice_reminder(*, invoice, actor=None, reminder_type="due", period_key=None):
    """Idempotent: one reminder per invoice/type/period. Returns (reminder, created)."""
    period_key = period_key or (str(invoice.due_date) if invoice.due_date else "no-due-date")
    key = f"{invoice.pk}:{reminder_type}:{period_key}"[:120]
    existing = InvoiceReminder.objects.filter(idempotency_key=key).first()
    if existing:
        return existing, False
    reminder = InvoiceReminder.objects.create(invoice=invoice, reminder_type=reminder_type, idempotency_key=key, created_by=actor)
    record_event(actor=actor, action="invoice.reminder_recorded", target=invoice, metadata={"type": reminder_type, "period": str(period_key)})
    notify_brand_members(invoice.brand, title=f"Invoice reminder: {invoice.invoice_number}", body=f"Reminder ({reminder_type}) recorded for outstanding {invoice.currency} {invoice.outstanding_balance}. This is an in-app reminder record.", notification_type="invoice", related=invoice, permission="finance")
    return reminder, True


def send_due_reminders(today=None):
    today = today or timezone.localdate()
    count = 0
    for invoice in Invoice.objects.filter(status__in=[Invoice.Status.ISSUED, Invoice.Status.PARTIALLY_PAID, Invoice.Status.OVERDUE]):
        if invoice.due_date and invoice.due_date <= today + datetime.timedelta(days=7) and invoice.outstanding_balance > 0:
            _, created = send_invoice_reminder(invoice=invoice, reminder_type="due_soon" if invoice.due_date >= today else "overdue", period_key=str(invoice.due_date))
            count += 1 if created else 0
    return count
