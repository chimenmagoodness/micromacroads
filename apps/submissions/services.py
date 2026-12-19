import os
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from apps.audit.services import record_event
from apps.brands.permissions import require_brand_permission
from apps.deliverables.models import Deliverable
from apps.notifications.services import notify, notify_brand_members
from apps.reservations.models import Participant, Reservation
from .models import MetricSnapshot, Submission, SubmissionReview

ALLOWED_EXTENSIONS = {".mp4", ".mov", ".jpg", ".jpeg", ".png", ".webp", ".pdf", ".txt"}
MAX_UPLOAD_BYTES = 50 * 1024 * 1024


def validate_upload(uploaded_file):
    if not uploaded_file:
        return
    ext = os.path.splitext(uploaded_file.name)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValidationError(f"File type '{ext}' is not allowed.")
    if getattr(uploaded_file, "size", 0) and uploaded_file.size > MAX_UPLOAD_BYTES:
        raise ValidationError("File exceeds the 50 MB limit.")
    # Never trust extension alone / never execute uploads: files are stored, not run.


@transaction.atomic
def create_submission(*, participant, deliverable, actor, url="", uploaded_file=None, file_reference="", platform="", caption="", description=""):
    if actor.suspended_at or not actor.is_active:
        raise PermissionDenied("Suspended accounts cannot submit work.")
    if participant.creator.user_id != actor.pk:
        raise PermissionDenied("Creators can submit only for their own participation.")
    if deliverable.participant_id != participant.pk:
        raise ValidationError("Deliverable does not belong to this participant.")
    if participant.reservation.status not in (Reservation.Status.ACTIVE, Reservation.Status.APPROVED, Reservation.Status.SUBMITTED, Reservation.Status.UNDER_REVIEW):
        raise ValidationError("Reservation is not active; you cannot submit.")
    if not url and not uploaded_file and not file_reference:
        raise ValidationError("Provide a published URL or a file/reference.")
    validate_upload(uploaded_file)
    submission = Submission.objects.create(
        participant=participant, deliverable=deliverable, campaign=participant.campaign, creator=participant.creator,
        url=url, uploaded_file=uploaded_file, file_reference=file_reference, platform=platform or deliverable.platform,
        caption=caption, description=description, status=Submission.Status.SUBMITTED,
    )
    deliverable.status = Deliverable.Status.SUBMITTED
    deliverable.save(update_fields=["status", "updated_at"])
    participant.status = Participant.Status.SUBMITTED
    participant.save(update_fields=["status", "updated_at"])
    reservation = participant.reservation
    if reservation.status == Reservation.Status.ACTIVE:
        reservation.status = Reservation.Status.SUBMITTED
        reservation.expires_at = None  # submitted within hold -> no longer expiring as a temporary hold
        reservation.save(update_fields=["status", "expires_at", "updated_at"])
    record_event(actor=actor, action="submission.created", target=submission)
    notify_brand_members(participant.campaign.brand, title="Submission received", body=f"A submission was received for '{participant.campaign.title}'.", notification_type="submission", related=submission, permission="review")
    try:
        from apps.verification.services import run_content_checks
        from apps.fraud_detection.services import assess_submission
        run_content_checks(submission=submission, actor=actor)
        assess_submission(submission)
    except Exception:
        import logging
        logging.getLogger(__name__).warning("Verification/fraud checks failed for submission %s", submission.pk, exc_info=True)
    return submission


@transaction.atomic
def review_submission(*, submission, actor, decision, reason="", feedback=""):
    """decision: approved | revision_requested | rejected | under_review | escalated.
    Content approval is separate from performance qualification (see metric services)."""
    if not (actor.is_superuser or actor.role in ("admin", "staff")):
        require_brand_permission(actor, submission.campaign.brand, "review")
    decision = (decision or "").strip().lower()
    mapping = {
        "approve": Submission.Status.APPROVED, "approved": Submission.Status.APPROVED,
        "revision": Submission.Status.REVISION_REQUESTED, "revision_requested": Submission.Status.REVISION_REQUESTED,
        "reject": Submission.Status.REJECTED, "rejected": Submission.Status.REJECTED,
        "under_review": Submission.Status.UNDER_REVIEW,
        "escalate": Submission.Status.ESCALATED, "escalated": Submission.Status.ESCALATED,
    }
    if decision not in mapping:
        raise ValidationError("Unknown review decision.")
    new_status = mapping[decision]
    if new_status in (Submission.Status.REJECTED,) and not reason.strip():
        raise ValidationError("A rejection reason is required.")
    if new_status == Submission.Status.REVISION_REQUESTED and not (feedback.strip() or reason.strip()):
        raise ValidationError("Revision requests require clear feedback.")
    entry = {"decision": new_status, "reason": reason, "feedback": feedback, "reviewer_id": str(actor.pk), "at": timezone.now().isoformat()}
    submission.status = new_status
    submission.feedback = feedback or submission.feedback
    submission.rejection_reason = reason if new_status == Submission.Status.REJECTED else submission.rejection_reason
    submission.reviewed_at = timezone.now()
    submission.review_history = list(submission.review_history or []) + [entry]
    submission.save(update_fields=["status", "feedback", "rejection_reason", "reviewed_at", "review_history", "updated_at"])
    SubmissionReview.objects.create(submission=submission, reviewer=actor, decision=new_status, reason=reason, feedback=feedback)
    deliverable = submission.deliverable
    deliverable.status = new_status
    if new_status == Submission.Status.REVISION_REQUESTED:
        deliverable.revision_count += 1
    if new_status == Submission.Status.APPROVED:
        deliverable.approval_reason = reason or feedback
    if new_status == Submission.Status.REJECTED:
        deliverable.rejection_reason = reason
    deliverable.review_history = list(deliverable.review_history or []) + [entry]
    deliverable.save()
    participant = submission.participant
    if new_status == Submission.Status.APPROVED:
        if not deliverable.participant.deliverables.exclude(status=Submission.Status.APPROVED).exists():
            participant.status = Participant.Status.APPROVED
        else:
            participant.status = Participant.Status.IN_PROGRESS
    elif new_status in (Submission.Status.REVISION_REQUESTED,):
        participant.status = Participant.Status.IN_PROGRESS
    elif new_status == Submission.Status.REJECTED:
        participant.status = Participant.Status.REJECTED
    else:
        participant.status = Participant.Status.UNDER_REVIEW
    participant.save(update_fields=["status", "updated_at"])
    record_event(actor=actor, action=f"submission.{new_status}", target=submission, metadata={"reason": reason[:200]})
    notify(recipient=submission.creator.user, title=f"Submission {new_status.replace('_', ' ')}", body=feedback or reason or f"Your submission for '{submission.campaign.title}' was {new_status}.", notification_type="submission", related=submission)
    try:
        from apps.reputation.services import recompute_reputation
        recompute_reputation(submission.creator)
    except Exception:
        import logging
        logging.getLogger(__name__).warning("Reputation recompute failed for creator %s", submission.creator_id, exc_info=True)
    return submission


@transaction.atomic
def record_metric_snapshot(*, participant, actor, views=0, likes=0, comments=0, shares=0, platform="", external_content_reference="", observed_at=None, unavailable_reason="", extra_metrics=None, submission=None, source=None, verification_status=None, collection_method=None):
    """Manual entry by default. Non-manual provenance (api/public_observed) may only be
    set by staff or a system collector (actor=None from a provider task) — never by
    a creator labelling their own numbers as API-verified."""
    is_system = actor is None
    is_staff = bool(actor and (actor.is_superuser or getattr(actor, "role", "") in ("admin", "staff")))
    if source and source != MetricSnapshot.Source.MANUAL and not (is_system or is_staff):
        raise PermissionDenied("Only staff or a configured metric provider may record API/public metrics.")
    if not is_system:
        is_creator = participant.creator.user_id == actor.pk
        is_brand_reviewer = False
        if not is_creator and not is_staff:
            from apps.brands.permissions import has_brand_permission
            is_brand_reviewer = has_brand_permission(actor, participant.campaign.brand, "review")
            if not is_brand_reviewer:
                raise PermissionDenied("Only the creator, a brand reviewer, or staff may record metrics.")
    snap = MetricSnapshot.objects.create(
        participant=participant, submission=submission, campaign=participant.campaign, creator=participant.creator,
        platform=platform, external_content_reference=external_content_reference,
        views=int(views or 0), likes=int(likes or 0), comments=int(comments or 0), shares=int(shares or 0),
        extra_metrics=extra_metrics or {}, source=source or MetricSnapshot.Source.MANUAL,
        verification_status=verification_status or MetricSnapshot.Verification.MANUAL, collection_method=collection_method or "manual_entry",
        unavailable_reason=unavailable_reason, observed_at=observed_at or timezone.now(), recorded_by=actor if not is_system else None,
    )
    record_event(actor=actor, action="metric_snapshot.recorded", target=snap, metadata={"source": snap.source, "collection_method": snap.collection_method})
    try:
        from apps.fraud_detection.services import assess_metric_snapshot
        assess_metric_snapshot(snap)
    except Exception:
        import logging
        logging.getLogger(__name__).warning("Fraud assessment failed for snapshot %s", snap.pk, exc_info=True)
    return snap


def latest_snapshot(participant):
    return participant.metric_snapshots.order_by("-observed_at", "-created_at").first()


def qualification_status(participant):
    """ALL non-zero minimums must be met. Views alone never qualify."""
    campaign = participant.campaign
    snap = latest_snapshot(participant)
    requirements = {"views": campaign.minimum_views, "likes": campaign.minimum_likes, "comments": campaign.minimum_comments, "shares": campaign.minimum_shares}
    if not snap:
        return {"qualified": False, "reason": "no_metric_snapshot", "requirements": requirements, "snapshot": None}
    failures = []
    for field, minimum in requirements.items():
        if minimum and getattr(snap, field) < minimum:
            failures.append(field)
    return {"qualified": not failures, "reason": "meets_all_requirements" if not failures else f"below: {', '.join(failures)}", "requirements": requirements, "snapshot": snap, "verification_status": snap.verification_status, "source": snap.source}
