import hashlib
import secrets
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from apps.accounts.services import is_staff_or_admin
from apps.audit.services import record_event
from apps.notifications.services import notify
from apps.social_accounts.models import SocialAccount
from .ai import analyze_with_openai, run_local_checks
from .models import ContentVerification, SocialVerificationRequest


@transaction.atomic
def run_content_checks(*, submission, actor=None):
    checks = run_local_checks(submission)
    text = f"Campaign: {submission.campaign.title}\nPlatform: {submission.platform}\nCaption: {submission.caption}\nDescription: {submission.description}\nChecks: {checks}"
    ai_status, ai_findings = analyze_with_openai(text)
    verification, _ = ContentVerification.objects.update_or_create(
        submission=submission,
        defaults={
            "campaign": submission.campaign, "creator": submission.creator,
            "status": ContentVerification.Status.MANUAL_REVIEW if any(c["result"] == "fail" for c in checks) else ContentVerification.Status.CHECKS_COMPLETED,
            "checks": checks, "ai_provider": "openai" if ai_status == "completed" else "local_rules",
            "ai_status": ai_status, "ai_findings": ai_findings,
        },
    )
    record_event(actor=actor, action="content_verification.checks_run", target=verification, metadata={"ai_status": ai_status, "fails": sum(c["result"] == "fail" for c in checks)})
    return verification


@transaction.atomic
def request_social_verification(*, social_account, actor, evidence_url="", evidence_note=""):
    if social_account.creator.user_id != actor.pk:
        raise PermissionDenied("Creators can request verification only for their own social accounts.")
    if actor.suspended_at or not actor.is_active:
        raise PermissionDenied("Suspended accounts cannot request verification.")
    raw_code = secrets.token_urlsafe(16)
    req = SocialVerificationRequest.objects.create(
        social_account=social_account, creator=social_account.creator, requested_by=actor,
        method="manual_profile_review", verification_code_hash=hashlib.sha256(raw_code.encode()).hexdigest(),
        evidence_url=evidence_url, evidence_note=evidence_note,
    )
    record_event(actor=actor, action="social_verification.requested", target=req)
    # The raw code is returned once: the creator displays it on their profile for staff to confirm.
    return req, raw_code


@transaction.atomic
def review_social_verification(*, request_obj, actor, decision, reason=""):
    if not is_staff_or_admin(actor):
        raise PermissionDenied("Social verification decisions require staff/admin. Creators cannot verify themselves.")
    decision = (decision or "").lower()
    if decision not in ("approved", "rejected"):
        raise ValidationError("Decision must be approved or rejected.")
    if decision == "rejected" and not reason.strip():
        raise ValidationError("A rejection reason is required.")
    request_obj.status = decision
    request_obj.review_reason = reason
    request_obj.reviewed_by = actor
    request_obj.reviewed_at = timezone.now()
    request_obj.save(update_fields=["status", "review_reason", "reviewed_by", "reviewed_at", "updated_at"])
    if decision == "approved":
        account = request_obj.social_account
        account.verification_status = SocialAccount.Verification.VERIFIED
        account.verification_method = request_obj.method
        account.verified_at = timezone.now()
        account.save(update_fields=["verification_status", "verification_method", "verified_at", "updated_at"])
    record_event(actor=actor, action=f"social_verification.{decision}", target=request_obj)
    notify(recipient=request_obj.creator.user, title=f"Social account verification {decision}", body=reason or "Review completed.", notification_type="system", related=request_obj)
    return request_obj
