"""Explainable, rule-based fraud signals (Part 3 foundation).

Scores are sums of documented signals, capped at 100. They flag cases for human
review — they never auto-reject content or creators.
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from apps.accounts.services import is_staff_or_admin
from apps.audit.services import record_event
from apps.verification.ai import platform_domain_matches
from .models import FraudAssessment, FraudSignal

WEIGHTS = {
    "duplicate_url_other_creator": 40,
    "duplicate_url_same_creator": 20,
    "platform_domain_mismatch": 25,
    "likes_exceed_views": 30,
    "metric_spike": 25,
    "rapid_submissions": 15,
    "missing_disclosure": 10,
    "high_rejection_rate": 25,
    "prohibited_content_match": 20,
}


def _level(score):
    if score >= 75:
        return FraudAssessment.Level.CRITICAL
    if score >= 50:
        return FraudAssessment.Level.HIGH
    if score >= 25:
        return FraudAssessment.Level.MEDIUM
    return FraudAssessment.Level.LOW


@transaction.atomic
def _create_assessment(*, subject_type, subject_id, creator=None, campaign=None, submission=None, signals):
    score = min(sum(WEIGHTS.get(s[0], 10) for s in signals), 100)
    assessment = FraudAssessment.objects.create(
        subject_type=subject_type, subject_id=str(subject_id), creator=creator, campaign=campaign, submission=submission,
        score=score, level=_level(score),
    )
    for signal_type, severity, detail, evidence in signals:
        FraudSignal.objects.create(assessment=assessment, signal_type=signal_type, severity=severity, detail=detail, evidence=evidence or {})
    return assessment


def assess_submission(submission):
    from apps.submissions.models import Submission
    signals = []
    if submission.url:
        others = Submission.objects.filter(url=submission.url).exclude(pk=submission.pk)
        if others.filter(campaign=submission.campaign).exclude(creator=submission.creator).exists() or others.exclude(creator=submission.creator).exists():
            signals.append(("duplicate_url_other_creator", "high", "Same published URL submitted by another creator.", {"url": submission.url}))
        elif others.filter(creator=submission.creator).exists():
            signals.append(("duplicate_url_same_creator", "medium", "Same URL submitted more than once by this creator.", {"url": submission.url}))
        match = platform_domain_matches(submission.url, submission.platform or submission.deliverable.platform)
        if match is False:
            signals.append(("platform_domain_mismatch", "medium", "URL domain does not match declared platform.", {"url": submission.url, "platform": submission.platform}))
    text = f"{submission.caption or ''} {submission.description or ''}".lower()
    if submission.campaign_id and not any(m in text for m in ("#ad", "#sponsored", "paid partnership", "sponsored")):
        signals.append(("missing_disclosure", "low", "No ad-disclosure marker in caption.", {}))
    verification = getattr(submission, "verification", None)
    if verification and any(c.get("name") == "prohibited_content_keywords" and c.get("result") == "fail" for c in (verification.checks or [])):
        signals.append(("prohibited_content_match", "medium", "Caption matched campaign prohibited-content terms (see verification checks).", {}))
    recent = Submission.objects.filter(creator=submission.creator, created_at__gte=timezone.now() - timezone.timedelta(hours=1)).exclude(pk=submission.pk).count()
    if recent >= 5:
        signals.append(("rapid_submissions", "medium", "More than 5 submissions in the last hour.", {"recent_count": recent}))
    creator = submission.creator
    return _create_assessment(subject_type="submission", subject_id=submission.pk, creator=creator, campaign=submission.campaign, submission=submission, signals=signals)


def assess_metric_snapshot(snapshot):
    signals = []
    if snapshot.likes > snapshot.views:
        signals.append(("likes_exceed_views", "high", "Likes exceed views in this snapshot.", {"views": snapshot.views, "likes": snapshot.likes}))
    participant = snapshot.participant
    if participant:
        prev = participant.metric_snapshots.filter(observed_at__lt=snapshot.observed_at).exclude(pk=snapshot.pk).order_by("-observed_at").first()
        if prev and prev.views > 0 and snapshot.views > 10 * prev.views and snapshot.views - prev.views > 1000:
            signals.append(("metric_spike", "medium", "Views spiked more than 10x vs previous snapshot.", {"previous_views": prev.views, "views": snapshot.views}))
    return _create_assessment(subject_type="metric_snapshot", subject_id=snapshot.pk, creator=snapshot.creator, campaign=snapshot.campaign, submission=snapshot.submission, signals=signals)


def assess_creator(creator):
    from apps.submissions.models import Submission
    signals = []
    subs = Submission.objects.filter(creator=creator)
    rejected = subs.filter(status="rejected").count()
    total = subs.exclude(status="draft").count()
    if total >= 3 and rejected / total > 0.5:
        signals.append(("high_rejection_rate", "medium", "More than half of reviewed submissions were rejected.", {"rejected": rejected, "total_reviewed": total}))
    open_high = FraudAssessment.objects.filter(creator=creator, status="open", score__gte=50).count()
    if open_high >= 2:
        signals.append(("rapid_submissions", "high", "Multiple open high-risk fraud assessments.", {"open_high": open_high}))
    return _create_assessment(subject_type="creator", subject_id=creator.pk, creator=creator, signals=signals)


@transaction.atomic
def review_assessment(*, assessment, actor, status_name, note=""):
    if not is_staff_or_admin(actor):
        raise PermissionDenied("Fraud assessment review requires staff/admin.")
    if status_name not in FraudAssessment.Status.values:
        raise ValidationError("Unknown assessment status.")
    assessment.status = status_name
    assessment.review_note = note
    assessment.reviewed_by = actor
    assessment.reviewed_at = timezone.now()
    assessment.save(update_fields=["status", "review_note", "reviewed_by", "reviewed_at", "updated_at"])
    record_event(actor=actor, action=f"fraud_assessment.{status_name}", target=assessment, metadata={"score": assessment.score, "level": assessment.level})
    return assessment


def assess(*args, **kwargs):
    """Backwards-compatible entry point: assess a submission snapshot/creator by type."""
    if "submission" in kwargs:
        a = assess_submission(kwargs["submission"])
    elif "snapshot" in kwargs:
        a = assess_metric_snapshot(kwargs["snapshot"])
    elif "creator" in kwargs:
        a = assess_creator(kwargs["creator"])
    elif args:
        a = assess_submission(args[0])
    else:
        return {"risk_score": None, "status": "not_configured", "note": "Pass submission=, snapshot= or creator=."}
    return {"risk_score": a.score, "status": a.status, "level": a.level, "assessment_id": str(a.pk)}


# --- Advanced fraud: signal aggregation & pattern detection ---


def aggregate_signals(subject_type, subject_id):
    """Return all open/active signals for a subject (creator, submission, snapshot)."""
    qs = FraudSignal.objects.filter(assessment__subject_type=subject_type, assessment__subject_id=str(subject_id))
    return qs


def assess_creator_patterns(creator):
    """Aggregate a creator's risk across submissions, snapshots and assessments."""
    from apps.submissions.models import Submission
    signals = []
    total_subs = Submission.objects.filter(creator=creator).count()
    rejected = Submission.objects.filter(creator=creator, status=Submission.Status.REJECTED).count()
    if total_subs >= 5 and rejected / total_subs > 0.6:
        signals.append(("high_rejection_cluster", "high", "Creator rejection cluster >60% across 5+ submissions.", {"total": total_subs, "rejected": rejected}))
    open_critical = FraudAssessment.objects.filter(creator=creator, status="open", level=FraudAssessment.Level.CRITICAL).count()
    if open_critical >= 1:
        signals.append(("open_critical_assessments", "critical", "Creator has open critical fraud assessments.", {"count": open_critical}))
    score = min(sum(WEIGHTS.get(s[0], 15) for s in signals), 100)
    return {"creator": str(creator.pk), "score": score, "level": _level(score), "signals": [s[0] for s in signals], "signals_detail": signals}


def creator_risk_summary(creator):
    agg = assess_creator_patterns(creator)
    latest = FraudAssessment.objects.filter(creator=creator).order_by("-created_at").first()
    return {
        "creator_id": str(creator.pk),
        "aggregated_score": agg["score"],
        "aggregated_level": agg["level"],
        "latest_assessment": None if not latest else {"score": latest.score, "level": latest.level, "status": latest.status},
        "signal_count": len(agg["signals_detail"]),
    }

