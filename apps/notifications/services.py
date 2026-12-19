from django.apps import apps
from django.core.exceptions import PermissionDenied


def notify(*, recipient, title, body="", notification_type="system", related=None, send_email=True):
    Notification = apps.get_model("notifications", "Notification")
    kwargs = {"recipient": recipient, "title": title[:200], "body": body, "notification_type": notification_type}
    if related is not None:
        kwargs["related_type"] = related._meta.label
        kwargs["related_id"] = str(related.pk)
    notification = Notification.objects.create(email_status="pending" if send_email else "skipped", **kwargs)
    if send_email:
        try:
            from .tasks import send_notification_email
            send_notification_email.delay(str(notification.pk))
        except Exception:
            import logging
            logging.getLogger(__name__).warning("Could not queue notification email %s", notification.pk, exc_info=True)
            notification.email_status = "failed"
            notification.email_error = "queue failed"
            notification.save(update_fields=["email_status", "email_error"])
    return notification


def notify_brand_members(brand, *, title, body="", notification_type="system", related=None, permission=None):
    from apps.brands.permissions import accessible_brands
    from apps.brands.models import BrandMembership
    qs = BrandMembership.objects.filter(brand=brand, status=BrandMembership.Status.ACTIVE).select_related("user")
    if permission:
        from apps.brands.permissions import ROLE_PERMISSIONS
        qs = [m for m in qs if permission in ROLE_PERMISSIONS.get(m.role, set())]
        users = [m.user for m in qs]
    else:
        users = [m.user for m in qs]
    # Fallback: brand owner user (covers pre-membership legacy profiles)
    if not users and getattr(brand, "user", None):
        users = [brand.user]
    return [notify(recipient=u, title=title, body=body, notification_type=notification_type, related=related) for u in users if u and u.is_active and not u.suspended_at]
