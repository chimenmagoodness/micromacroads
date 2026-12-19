import hashlib
import hmac
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.analytics import services as analytics_services
from apps.analytics.models import PerformanceSnapshot
from apps.brands.models import BrandProfile
from apps.brands.services import ensure_owner_membership
from apps.campaigns import services as campaign_services
from apps.campaigns.models import Campaign
from apps.creators.models import CreatorProfile
from apps.fraud_detection import services as fraud_services
from apps.fraud_detection.models import FraudAssessment
from apps.payments.services_provider import PaymentNotConfigured, initialize_transaction, provider_status, verify_webhook as verify_paystack_webhook
from apps.reputation.services import recompute_reputation
from apps.reservations import services as reservation_services
from apps.social_accounts.models import SocialAccount
from apps.social_accounts.providers import DemoProvider, ManualProvider, PlatformApiProvider, get_provider
from apps.social_accounts.services import collect_for_submission
from apps.submissions import services as submission_services
from apps.submissions.models import Submission
from apps.verification import services as verification_services
from apps.verification.models import ContentVerification

PASSWORD = "Complex-pass-456!"


def make_brand(email="p3brand@example.test"):
    user = User.objects.create_user(email=email, username=email.split("@")[0], password=PASSWORD, role=User.Role.BRAND)
    brand = BrandProfile.objects.create(user=user, company_name="P3 Brand")
    ensure_owner_membership(brand, user)
    return user, brand


def make_creator(email="p3creator@example.test"):
    user = User.objects.create_user(email=email, username=email.split("@")[0], password=PASSWORD, role=User.Role.CREATOR)
    return user, CreatorProfile.objects.create(user=user, display_name="P3 Creator", is_public=True)


def make_staff(email="p3staff@example.test"):
    u, _ = User.objects.get_or_create(email=email, defaults={"username": "p3staffx", "role": User.Role.STAFF})
    return u


def published_campaign(brand_user, brand, **over):
    data = dict(title="P3 Camp", brief="Brief", platforms=["tiktok"], required_deliverables=[{"title": "Video", "type": "video", "platform": "tiktok"}], total_budget=Decimal("1000"), reward_per_creator=Decimal("100"), max_capacity=5, currency="NGN", minimum_views=1000, minimum_likes=100, submission_deadline=timezone.now() + timedelta(days=30), prohibited_content="alcohol\ntobacco")
    data.update(over)
    c = campaign_services.create_campaign(brand=brand, actor=brand_user, **data)
    campaign_services.submit_for_review(campaign=c, actor=brand_user)
    campaign_services.publish_campaign(campaign=c, actor=make_staff())
    return c


def setup_participation():
    brand_user, brand = make_brand()
    creator_user, creator = make_creator()
    campaign = published_campaign(brand_user, brand)
    reservation_services.reserve_campaign(campaign=campaign, creator_profile=creator, actor=creator_user)
    reservation_services.approve_reservation(reservation=campaign.reservations.first(), actor=brand_user)
    deliverable = creator.deliverables.first()
    return brand_user, brand, creator_user, creator, campaign, deliverable


class ContentVerificationTests(TestCase):
    def test_local_checks_disclosure_and_platform(self):
        brand_user, brand, creator_user, creator, campaign, deliverable = setup_participation()
        sub = submission_services.create_submission(participant=deliverable.participant, deliverable=deliverable, actor=creator_user, url="https://www.tiktok.com/@x/video/1", platform="tiktok", caption="My morning routine #ad")
        v = ContentVerification.objects.get(submission=sub)
        by_name = {c["name"]: c["result"] for c in v.checks}
        self.assertEqual(by_name["ad_disclosure"], "pass")
        self.assertEqual(by_name["platform_domain_match"], "pass")
        self.assertEqual(v.ai_status, "not_configured")

    def test_prohibited_keyword_and_platform_mismatch_flagged(self):
        brand_user, brand, creator_user, creator, campaign, deliverable = setup_participation()
        sub = submission_services.create_submission(participant=deliverable.participant, deliverable=deliverable, actor=creator_user, url="https://instagram.com/p/abc", platform="tiktok", caption="Love alcohol brands")
        v = ContentVerification.objects.get(submission=sub)
        by_name = {c["name"]: c["result"] for c in v.checks}
        self.assertEqual(by_name["prohibited_content_keywords"], "fail")
        self.assertEqual(by_name["platform_domain_match"], "fail")
        self.assertEqual(v.status, "manual_review")

    def test_duplicate_url_detected(self):
        brand_user, brand, creator_user, creator, campaign, deliverable = setup_participation()
        submission_services.create_submission(participant=deliverable.participant, deliverable=deliverable, actor=creator_user, url="https://www.tiktok.com/@x/video/dup", platform="tiktok", caption="One #ad")
        # Second creator submits same URL
        u2, c2 = make_creator("p3creator2@example.test")
        reservation_services.reserve_campaign(campaign=campaign, creator_profile=c2, actor=u2)
        d2 = c2.deliverables.first()
        sub2 = submission_services.create_submission(participant=d2.participant, deliverable=d2, actor=u2, url="https://www.tiktok.com/@x/video/dup", platform="tiktok", caption="Two #ad")
        v2 = ContentVerification.objects.get(submission=sub2)
        self.assertEqual({c["name"]: c["result"] for c in v2.checks}["duplicate_url"], "fail")
        assessment = FraudAssessment.objects.filter(submission=sub2).order_by("-score").first()
        self.assertIsNotNone(assessment)
        self.assertGreaterEqual(assessment.score, 40)


class SocialVerificationTests(TestCase):
    def test_staff_only_verification_and_creator_cannot_self_verify(self):
        _, creator = make_creator()
        creator_user = creator.user
        account = SocialAccount.objects.create(creator=creator, platform="tiktok", handle="@me", profile_url="https://www.tiktok.com/@me")
        req, code = verification_services.request_social_verification(social_account=account, actor=creator_user, evidence_url="https://www.tiktok.com/@me")
        self.assertTrue(code)
        self.assertEqual(account.verification_status, "unverified")
        with self.assertRaises(PermissionDenied):
            verification_services.review_social_verification(request_obj=req, actor=creator_user, decision="approved")
        verification_services.review_social_verification(request_obj=req, actor=make_staff(), decision="approved")
        account.refresh_from_db()
        self.assertEqual(account.verification_status, "verified")
        self.assertEqual(account.verification_method, "manual_profile_review")

    def test_other_creator_cannot_request_for_someone_else(self):
        _, creator = make_creator()
        _, other = make_creator("p3other@example.test")
        account = SocialAccount.objects.create(creator=creator, platform="instagram", handle="@me", profile_url="https://instagram.com/me")
        with self.assertRaises(PermissionDenied):
            verification_services.request_social_verification(social_account=account, actor=other.user)


class FraudReputationAnalyticsTests(TestCase):
    def test_likes_exceed_views_signal(self):
        brand_user, brand, creator_user, creator, campaign, deliverable = setup_participation()
        sub = submission_services.create_submission(participant=deliverable.participant, deliverable=deliverable, actor=creator_user, url="https://www.tiktok.com/@x/v9", platform="tiktok", caption="Hi #ad")
        snap = submission_services.record_metric_snapshot(participant=deliverable.participant, actor=creator_user, views=10, likes=9999)
        a = FraudAssessment.objects.filter(subject_type="metric_snapshot", subject_id=str(snap.pk)).first()
        self.assertIsNotNone(a)
        self.assertIn("likes_exceed_views", [s.signal_type for s in a.signals.all()])

    def test_creator_cannot_label_metrics_api_verified(self):
        brand_user, brand, creator_user, creator, campaign, deliverable = setup_participation()
        with self.assertRaises(PermissionDenied):
            submission_services.record_metric_snapshot(participant=deliverable.participant, actor=creator_user, views=100, likes=1, source="api", verification_status="verified")

    def test_reputation_formula(self):
        brand_user, brand, creator_user, creator, campaign, deliverable = setup_participation()
        sub = submission_services.create_submission(participant=deliverable.participant, deliverable=deliverable, actor=creator_user, url="https://www.tiktok.com/@x/v10", platform="tiktok", caption="Hi #ad")
        submission_services.review_submission(submission=sub, actor=brand_user, decision="approved")
        rep = recompute_reputation(creator)
        self.assertEqual(rep.approved_submissions, 1)
        self.assertIsNotNone(rep.score)
        self.assertGreater(rep.score, Decimal("0"))

    def test_analytics_totals_use_latest_snapshot_per_participant(self):
        brand_user, brand, creator_user, creator, campaign, deliverable = setup_participation()
        submission_services.record_metric_snapshot(participant=deliverable.participant, actor=creator_user, views=100, likes=10)
        submission_services.record_metric_snapshot(participant=deliverable.participant, actor=creator_user, views=5000, likes=500)
        perf = analytics_services.campaign_performance(campaign)
        self.assertEqual(perf["views"], 5000)
        self.assertEqual(perf["qualified"], 1)
        n = analytics_services.refresh_performance_snapshots()
        self.assertGreaterEqual(n, 1)
        self.assertTrue(PerformanceSnapshot.objects.filter(campaign=campaign, creator=None).exists())


class ProviderAndPaymentsTests(TestCase):
    def test_unconfigured_providers_never_invent_metrics(self):
        self.assertFalse(ManualProvider().collect(url="https://x", platform="tiktok")["available"])
        self.assertFalse(PlatformApiProvider().collect(url="https://x", platform="tiktok")["available"])
        self.assertEqual(get_provider("nonsense").name, "manual")

    def test_demo_provider_snapshot_labelled_manual_and_deduped(self):
        brand_user, brand, creator_user, creator, campaign, deliverable = setup_participation()
        sub = submission_services.create_submission(participant=deliverable.participant, deliverable=deliverable, actor=creator_user, url="https://www.tiktok.com/@x/v11", platform="tiktok", caption="Hi #ad")
        snap, result = collect_for_submission(sub, provider=DemoProvider())
        self.assertIsNotNone(snap)
        self.assertEqual(snap.source, "manual")
        self.assertEqual(snap.verification_status, "manual_unverified")
        snap2, result2 = collect_for_submission(sub, provider=DemoProvider())
        self.assertIsNone(snap2)
        self.assertTrue(result2.get("duplicate"))

    def test_paystack_webhook_hmac_and_unconfigured_charge(self):
        body = b'{"event":"charge.success"}'
        secret = "sk_test_example"
        sig = hmac.new(secret.encode(), body, hashlib.sha512).hexdigest()
        self.assertTrue(verify_paystack_webhook(raw_body=body, signature=sig, secret=secret))
        self.assertFalse(verify_paystack_webhook(raw_body=b"{}", signature=sig, secret=secret))
        self.assertEqual(provider_status()["provider"], "paystack")
        with self.assertRaises(PaymentNotConfigured):
            initialize_transaction(email="a@example.test", amount=Decimal("10"))


class Part3ApiTests(TestCase):
    def setUp(self):
        from rest_framework.test import APIClient
        self.client = APIClient()
        self.brand_user, self.brand, self.creator_user, self.creator, self.campaign, self.deliverable = setup_participation()

    def test_fraud_assessments_staff_only(self):
        self.client.force_authenticate(self.creator_user)
        resp = self.client.get("/api/v1/fraud-assessments/")
        self.assertEqual(resp.status_code, 403)
        self.client.force_authenticate(make_staff())
        resp = self.client.get("/api/v1/fraud-assessments/")
        self.assertEqual(resp.status_code, 200)

    def test_content_verification_created_and_run_action(self):
        # Submission creation auto-runs checks
        submission_services.create_submission(participant=self.deliverable.participant, deliverable=self.deliverable, actor=self.creator_user, url="https://www.tiktok.com/@x/v12", platform="tiktok", caption="Hi #ad")
        self.client.force_authenticate(self.creator_user)
        resp = self.client.get("/api/v1/content-verifications/")
        self.assertEqual(resp.status_code, 200)
        self.assertGreaterEqual(resp.data["count"], 1)

    def test_campaign_analytics_scoped(self):
        self.client.force_authenticate(self.creator_user)
        resp = self.client.get(f"/api/v1/campaign-analytics/{self.campaign.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["campaign_id"], str(self.campaign.pk))
        other_user, _ = make_creator("p3outsider@example.test")
        self.client.force_authenticate(other_user)
        resp = self.client.get(f"/api/v1/campaign-analytics/{self.campaign.pk}/")
        self.assertEqual(resp.status_code, 403)

    def test_reputation_endpoint_own_profile_visible(self):
        sub = submission_services.create_submission(participant=self.deliverable.participant, deliverable=self.deliverable, actor=self.creator_user, url="https://www.tiktok.com/@x/v13", platform="tiktok", caption="Hi #ad")
        submission_services.review_submission(submission=sub, actor=self.brand_user, decision="approved")
        self.client.force_authenticate(self.creator_user)
        resp = self.client.get("/api/v1/reputation-profiles/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["count"], 1)
