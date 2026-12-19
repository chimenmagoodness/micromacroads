"""Tests for Part 5 advanced fraud detection signal aggregation."""
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.creators.models import CreatorProfile
from apps.campaigns import services as campaign_services
from apps.fraud_detection import services as fraud_services
from apps.fraud_detection.models import FraudAssessment
from apps.submissions import services as submission_services
from apps.submissions.models import Submission
from apps.reservations import services as reservation_services
from apps.deliverables.models import Deliverable


PASSWORD = "Complex-pass-456!"


def make_user(email, role=User.Role.CREATOR):
    return User.objects.create_user(email=email, username=email.split("@")[0], password=PASSWORD, role=role)


def make_creator(email="f5creator@example.test"):
    user = make_user(email, User.Role.CREATOR)
    return user, CreatorProfile.objects.create(user=user, display_name="F5 Creator", is_public=True)


def make_brand(email="f5brand@example.test"):
    user = make_user(email, User.Role.BRAND)
    from apps.brands.models import BrandProfile
    from apps.brands.services import ensure_owner_membership
    brand = BrandProfile.objects.create(user=user, company_name="F5 Brand")
    ensure_owner_membership(brand, user)
    return user, brand


def published_campaign(brand_user, brand, **over):
    from apps.brands.services import ensure_owner_membership
    ensure_owner_membership(brand, brand_user)
    data = dict(
        title="F5 Camp", brief="Brief", platforms=["tiktok"],
        required_deliverables=[{"title": "Video", "type": "video", "platform": "tiktok"}],
        total_budget=1000, reward_per_creator=100, max_capacity=5,
        currency="NGN", minimum_views=1000, minimum_likes=100,
        submission_deadline=timezone.now() + timezone.timedelta(days=30),
        prohibited_content="alcohol\ntobacco",
    )
    data.update(over)
    c = campaign_services.create_campaign(brand=brand, actor=brand_user, **data)
    campaign_services.submit_for_review(campaign=c, actor=brand_user)
    staff = User.objects.create_user(email="f5staff@example.test", username="f5staffx", password=PASSWORD, role=User.Role.STAFF)
    campaign_services.publish_campaign(campaign=c, actor=staff)
    return c


def setup_participation_with_submissions(creator, campaign, brand_user, statuses):
    """Reserve, approve, and create submissions with given statuses."""
    reservation_services.reserve_campaign(campaign=campaign, creator_profile=creator, actor=creator.user)
    reservation = campaign.reservations.first()
    reservation_services.approve_reservation(reservation=reservation, actor=brand_user)
    deliverable = Deliverable.objects.filter(participant__creator=creator).first()
    subs = []
    for i, status in enumerate(statuses):
        sub = submission_services.create_submission(
            participant=deliverable.participant, deliverable=deliverable,
            actor=creator.user, url=f"https://example.com/v{i}.mp4",
            caption="Check out this product!",
        )
        sub.status = status
        sub.save(update_fields=["status"])
        subs.append(sub)
    return subs


class CreatorPatternTests(TestCase):
    def test_no_submissions_no_assessments(self):
        _, creator = make_creator()
        result = fraud_services.assess_creator_patterns(creator)
        self.assertEqual(result["score"], 0)
        self.assertEqual(result["level"], FraudAssessment.Level.LOW)
        self.assertEqual(result["signals"], [])
        self.assertEqual(result["signals_detail"], [])

    def test_high_rejection_cluster(self):
        _, creator = make_creator()
        brand_user, brand = make_brand()
        campaign = published_campaign(brand_user, brand)
        # 5 submissions, 4 rejected (>60%)
        setup_participation_with_submissions(
            creator, campaign, brand_user,
            [Submission.Status.REJECTED] * 4 + [Submission.Status.APPROVED],
        )
        result = fraud_services.assess_creator_patterns(creator)
        self.assertIn("high_rejection_cluster", result["signals"])
        self.assertEqual(result["signals_detail"][0][0], "high_rejection_cluster")
        self.assertEqual(result["signals_detail"][0][1], "high")

    def test_rejection_at_threshold_not_above(self):
        _, creator = make_creator()
        brand_user, brand = make_brand()
        campaign = published_campaign(brand_user, brand)
        # 5 submissions, 3 rejected (60% exactly — not >60%)
        setup_participation_with_submissions(
            creator, campaign, brand_user,
            [Submission.Status.REJECTED] * 3 + [Submission.Status.APPROVED] * 2,
        )
        result = fraud_services.assess_creator_patterns(creator)
        self.assertNotIn("high_rejection_cluster", result["signals"])

    def test_fewer_than_5_submissions_no_cluster(self):
        _, creator = make_creator()
        brand_user, brand = make_brand()
        campaign = published_campaign(brand_user, brand)
        # 4 submissions, all rejected (100% but fewer than 5)
        setup_participation_with_submissions(
            creator, campaign, brand_user,
            [Submission.Status.REJECTED] * 4,
        )
        result = fraud_services.assess_creator_patterns(creator)
        self.assertNotIn("high_rejection_cluster", result["signals"])

    def test_open_critical_assessment(self):
        _, creator = make_creator()
        FraudAssessment.objects.create(
            creator=creator, subject_type="submission", subject_id="sub-1",
            score=90, level=FraudAssessment.Level.CRITICAL, status=FraudAssessment.Status.OPEN,
        )
        result = fraud_services.assess_creator_patterns(creator)
        self.assertIn("open_critical_assessments", result["signals"])
        self.assertEqual(result["signals_detail"][0][1], "critical")
        self.assertEqual(result["score"], 15)

    def test_combined_signals(self):
        _, creator = make_creator()
        brand_user, brand = make_brand()
        campaign = published_campaign(brand_user, brand)
        setup_participation_with_submissions(
            creator, campaign, brand_user,
            [Submission.Status.REJECTED] * 5,
        )
        FraudAssessment.objects.create(
            creator=creator, subject_type="submission", subject_id="sub-crit",
            score=85, level=FraudAssessment.Level.CRITICAL, status=FraudAssessment.Status.OPEN,
        )
        result = fraud_services.assess_creator_patterns(creator)
        self.assertIn("high_rejection_cluster", result["signals"])
        self.assertIn("open_critical_assessments", result["signals"])
        self.assertEqual(result["level"], FraudAssessment.Level.MEDIUM)


class CreatorRiskSummaryTests(TestCase):
    def test_no_assessments(self):
        _, creator = make_creator()
        summary = fraud_services.creator_risk_summary(creator)
        self.assertEqual(summary["creator_id"], str(creator.pk))
        self.assertEqual(summary["aggregated_score"], 0)
        self.assertEqual(summary["aggregated_level"], FraudAssessment.Level.LOW)
        self.assertIsNone(summary["latest_assessment"])
        self.assertEqual(summary["signal_count"], 0)

    def test_with_assessments(self):
        _, creator = make_creator()
        FraudAssessment.objects.create(
            creator=creator, subject_type="submission", subject_id="sub-1",
            score=70, level=FraudAssessment.Level.HIGH, status=FraudAssessment.Status.OPEN,
        )
        FraudAssessment.objects.create(
            creator=creator, subject_type="submission", subject_id="sub-2",
            score=90, level=FraudAssessment.Level.CRITICAL, status=FraudAssessment.Status.REVIEWED,
        )
        summary = fraud_services.creator_risk_summary(creator)
        self.assertEqual(summary["creator_id"], str(creator.pk))
        self.assertIsNotNone(summary["latest_assessment"])
        self.assertEqual(summary["latest_assessment"]["score"], 90)
        self.assertEqual(summary["latest_assessment"]["level"], FraudAssessment.Level.CRITICAL)
        self.assertEqual(summary["latest_assessment"]["status"], FraudAssessment.Status.REVIEWED)

    def test_aggregated_score_from_patterns(self):
        _, creator = make_creator()
        brand_user, brand = make_brand()
        campaign = published_campaign(brand_user, brand)
        setup_participation_with_submissions(
            creator, campaign, brand_user,
            [Submission.Status.REJECTED] * 5,
        )
        summary = fraud_services.creator_risk_summary(creator)
        self.assertEqual(summary["aggregated_level"], FraudAssessment.Level.LOW)
        self.assertGreater(summary["signal_count"], 0)
