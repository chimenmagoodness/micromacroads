import hashlib
import secrets
from datetime import timedelta
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import send_mail
from django.conf import settings
from django.utils import timezone
from apps.audit.services import record_event
from .models import EmailVerificationToken, User


def assert_active(user):
    if not user or not getattr(user, "is_authenticated", False):
        raise PermissionDenied("Authentication required.")
    if getattr(user, "suspended_at", None) or not user.is_active:
        raise PermissionDenied("This account is suspended and cannot perform this action.")


def is_platform_admin(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role == User.Role.ADMIN))


def is_staff_or_admin(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in (User.Role.ADMIN, User.Role.STAFF)))


def set_user_role(*, actor, target, new_role):
    if not is_platform_admin(actor):
        raise PermissionDenied("Only a Platform Admin may change roles.")
    if new_role not in User.Role.values:
        raise ValidationError("Unknown role.")
    old = target.role
    target.role = new_role
    target.save(update_fields=["role"])
    record_event(actor=actor, action="account.role_changed", target=target, metadata={"from": old, "to": new_role})
    return target


def suspend_user(*, actor, target, reason=""):
    if not is_staff_or_admin(actor):
        raise PermissionDenied("Staff/Admin only.")
    target.suspended_at = timezone.now()
    target.suspension_reason = (reason or "")[:240]
    target.save(update_fields=["suspended_at", "suspension_reason"])
    record_event(actor=actor, action="account.suspended", target=target, metadata={"reason": target.suspension_reason})
    return target


def reactivate_user(*, actor, target):
    if not is_staff_or_admin(actor):
        raise PermissionDenied("Staff/Admin only.")
    target.suspended_at = None
    target.suspension_reason = ""
    target.save(update_fields=["suspended_at", "suspension_reason"])
    record_event(actor=actor, action="account.reactivated", target=target)
    return target


def send_email_verification(user):
    if user.email_verified:
        return None
    raw = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw.encode()).hexdigest()
    EmailVerificationToken.objects.create(user=user, token_hash=token_hash, expires_at=timezone.now() + timedelta(hours=24))
    link_path = f"/accounts/verify-email/{raw}/"
    try:
        send_mail("Verify your micromacro Ads email", f"Open {link_path} within 24 hours to verify {user.email}.", settings.DEFAULT_FROM_EMAIL, [user.email], fail_silently=False)
    except Exception:
        # Token is persisted; delivery failure is logged by caller/log, never falsely marked verified.
        import logging
        logging.getLogger(__name__).warning("Email verification mail failed for user %s", user.pk, exc_info=True)
    return raw


def verify_email_token(raw_token):
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    token = EmailVerificationToken.objects.select_related("user").filter(token_hash=token_hash, used_at__isnull=True).first()
    if not token or token.expires_at < timezone.now():
        raise ValidationError("Verification link is invalid or expired.")
    token.used_at = timezone.now()
    token.save(update_fields=["used_at"])
    token.user.email_verified = True
    token.user.save(update_fields=["email_verified"])
    record_event(actor=token.user, action="account.email_verified", target=token.user)
    return token.user


def creator_profile_completion(profile):
    checks = [bool(profile.display_name), bool(profile.bio), bool(profile.country), bool(profile.profile_image), bool(profile.categories), bool(profile.languages), bool(profile.platforms), bool(profile.portfolio_links or profile.media_kit)]
    return round(sum(checks) / len(checks) * 100) if checks else 0
