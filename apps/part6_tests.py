"""Part 6 tests: advanced analytics, AI services (deterministic), campaign templates/recurring/bulk invites."""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.analytics import services as analytics_services
from apps.ai import services as ai_services
from apps.brands.models import BrandProfile
from apps.brands.services import ensure_owner_membership
from apps.campaigns import part6_services
from apps.campaigns.models import Campaign, CampaignTemplate, RecurringCampaignSchedule
from apps.creators.models import CreatorProfile
from apps.deliverables.models import Deliverable
from apps.payments.models import CreatorEarnings
from apps.reservations.models import Participant, Reservation
from apps.submissions.models import Submission, MetricSnapshot
from apps.subscription import services as subscription_services
from apps.workflow import services as workflow_services
from apps.workflow.models import WorkflowExecutionLog, WorkflowRule
from apps.reputation.tasks import recompute_all_reputations
from apps.creators.services import award_achievements_for_creator
from apps.creators.models import CreatorAchievement
from apps.crm import services as crm_services
from apps.crm.models import Lead
from apps.ai import governance as ai_governance
from apps.ai import AIBudgetExceeded, AIRateLimited
from apps.ai.models import AIUsageLog, AIUsageLimit
from apps.subscription.models import PlatformFeeRule, Subscription, SubscriptionPlan


PASSWORD = "Complex-pass-456!"


def _user(email, role=User.Role.CREATOR):
    return User.objects.create_user(email=email, username=email.split("@")[0], password=PASSWORD, role=role)


def _creator(email="p6-creator@example.test"):
    user = _user(email, User.Role.CREATOR)
    profile = CreatorProfile.objects.create(user=user, display_name="P6 Creator", niche="food", platforms=["tiktok"], is_public=True)
    return user, profile


def _brand(email="p6-brand@example.test"):
    user = _user(email, User.Role.BRAND)
    brand = BrandProfile.objects.create(user=user, company_name="P6 Brand", industry="food", country="NG", billing_email="b@example.test")
    ensure_owner_membership(brand, user)
    return user, brand


def _campaign(brand, brand_user, **over):
    from apps.campaigns import services as cs
    data = dict(
        title="P6 Campaign", brief="Test", platforms=["tiktok"], required_deliverables=[{"title": "Video", "type": "video", "platform": "tiktok"}],
        total_budget=Decimal("1000.00"), reward_per_creator=Decimal("100.00"), max_capacity=5,
        currency="NGN", minimum_views=100, minimum_likes=10, submission_deadline=timezone.now() + timedelta(days=30),
    )
    data.update(over)
    return cs.create_campaign(brand=brand, actor=brand_user, **data)


def _active_subscription(user, brand=None, creator=None):
    plan = SubscriptionPlan.objects.create(name="S", audience="brand" if brand else "creator", billing_interval="monthly", price=Decimal("0.00"))
    return subscription_services.create_subscription(plan=plan, user=user, brand=brand, creator=creator, actor=user)


class AdvancedAnalyticsTests(TestCase):
    def test_creator_overview_with_real_data(self):
        creator_user, creator = _creator()
        brand_user, brand = _brand()
        campaign = _campaign(brand, brand_user)
        reservation = Reservation.objects.create(campaign=campaign, creator=creator, status=Reservation.Status.ACTIVE)
        participant = Participant.objects.create(campaign=campaign, creator=creator, reservation=reservation, status=Participant.Status.RESERVED)
        MetricSnapshot.objects.create(participant=participant, views=5000, likes=500, comments=50, shares=50, platform="tiktok", observed_at=timezone.now(), campaign=campaign, creator=creator)
        CreatorEarnings.objects.create(creator=creator, campaign=campaign, participant=participant, amount=Decimal("100.00"), status="approved")

        data = analytics_services.creator_analytics_overview(creator=creator)
        self.assertEqual(data["campaigns"]["total"], 1)
        self.assertEqual(data["metrics"]["views"], 5000)
        self.assertEqual(data["metrics"]["likes"], 500)
        self.assertEqual(data["earnings"]["earned_total"], "100.00")

    def test_creator_insights_no_data(self):
        _, creator = _creator()
        data = analytics_services.creator_insights(creator=creator)
        self.assertTrue(any("No campaign participation" in i["message"] for i in data["insights"]))

    def test_brand_overview_and_campaign_analytics(self):
        brand_user, brand = _brand()
        _, creator = _creator()
        campaign = _campaign(brand, brand_user)
        reservation = Reservation.objects.create(campaign=campaign, creator=creator, status=Reservation.Status.ACTIVE)
        participant = Participant.objects.create(campaign=campaign, creator=creator, reservation=reservation, status=Participant.Status.RESERVED)
        MetricSnapshot.objects.create(participant=participant, views=1000, likes=100, comments=10, shares=5, platform="tiktok", observed_at=timezone.now(), campaign=campaign, creator=creator)

        overview = analytics_services.brand_analytics_overview(brand=brand)
        self.assertEqual(overview["campaigns"]["total"], 1)
        self.assertEqual(overview["metrics"]["views"], 1000)

        detail = analytics_services.brand_campaign_analytics(campaign=campaign)
        self.assertEqual(detail["participants"], 1)
        self.assertEqual(detail["metrics"]["views"], 1000)
        self.assertIsNotNone(detail["cost_per_view"])

    def test_platform_admin_intelligence_aggregates(self):
        brand_user, brand = _brand()
        _campaign(brand, brand_user)
        data = analytics_services.platform_admin_intelligence()
        self.assertIn("growth", data)
        self.assertIn("financial", data)
        self.assertIn("operational", data)


class AIDeterministicTests(TestCase):
    def test_creator_discovery_filters_public(self):
        creator_user, creator = _creator()
        _, creator2 = _creator(email="p6-creator2@example.test")
        CreatorProfile.objects.filter(pk=creator2.pk).update(is_public=False)
        _active_subscription(creator_user, creator=creator)
        result = ai_services.creator_discovery(user=creator_user, platforms=["tiktok"], page_size=20)
        self.assertTrue(result["ok"], result.get("error"))
        ids = [r["id"] for r in result["results"]]
        self.assertIn(str(creator.pk), ids)
        self.assertNotIn(str(creator2.pk), ids)

    def test_campaign_assistant_missing_campaign_raises(self):
        creator_user, _ = _creator()
        from django.core.exceptions import ObjectDoesNotExist
        with self.assertRaises(ObjectDoesNotExist):
            ai_services.campaign_assistant(campaign_id="00000000-0000-0000-0000-000000000000", user=creator_user)

    def test_performance_analyst_requires_scope(self):
        creator_user, _ = _creator()
        result = ai_services.performance_analyst(user=creator_user)
        self.assertFalse(result["ok"])

    def test_content_assistance_guidance(self):
        creator_user, creator = _creator()
        brand_user, brand = _brand()
        _active_subscription(creator_user, creator=creator)
        campaign = _campaign(brand, brand_user)
        reservation = Reservation.objects.create(campaign=campaign, creator=creator, status=Reservation.Status.ACTIVE)
        participant = Participant.objects.create(campaign=campaign, creator=creator, reservation=reservation, status=Participant.Status.RESERVED)
        deliverable = Deliverable.objects.create(participant=participant, campaign=campaign, creator=creator, title="Video deliverable")
        submission = Submission.objects.create(participant=participant, deliverable=deliverable, campaign=campaign, creator=creator, description="D")
        result = ai_services.content_assistance(submission_id=str(submission.pk), user=creator_user)
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(result["guidance"]["summary"]["status"], str(submission.status))


class CampaignTemplateRecurringBulkTests(TestCase):
    def test_create_campaign_from_template(self):
        brand_user, brand = _brand()
        template = CampaignTemplate.objects.create(brand=brand, name="Launch template", config={"campaign_type": "performance", "platforms": ["instagram"], "reward_per_creator": "250.00", "max_capacity": 3, "minimum_views": 500})
        campaign = part6_services.create_campaign_from_template(brand=brand, template=template, actor=brand_user, title="Launch")
        self.assertEqual(campaign.campaign_type, "performance")
        self.assertEqual(campaign.platforms, ["instagram"])
        self.assertEqual(campaign.reward_per_creator, Decimal("250.00"))
        self.assertEqual(campaign.max_capacity, 3)
        self.assertEqual(campaign.status, Campaign.Status.DRAFT)

    def test_recurring_schedule_run_due(self):
        brand_user, brand = _brand()
        template = CampaignTemplate.objects.create(brand=brand, name="Recurring template", config={"campaign_type": "affiliate"})
        schedule = RecurringCampaignSchedule.objects.create(
            brand=brand, template=template, name="Weekly launch", frequency="weekly",
            start_date=timezone.localdate(), next_run_at=timezone.now() - timedelta(minutes=1),
            campaign_config={},
        )
        created = part6_services.run_due_recurring_schedules()
        self.assertEqual(len(created), 1)
        again = part6_services.run_due_recurring_schedules()
        self.assertEqual(len(again), 0)
        self.assertEqual(RecurringCampaignSchedule.objects.get(pk=schedule.pk).last_occurrence_index, 1)

    def test_bulk_invite_respects_capacity_and_idempotency(self):
        brand_user, brand = _brand()
        campaign = _campaign(brand, brand_user, max_capacity=2)
        campaign.status = Campaign.Status.PUBLISHED
        campaign.save(update_fields=["status", "updated_at"])
        _, c1 = _creator(email="p6-b1@example.test")
        _, c2 = _creator(email="p6-b2@example.test")
        _, c3 = _creator(email="p6-b3@example.test")
        result = part6_services.bulk_invite_participants(campaign=campaign, creator_ids=[str(c1.pk), str(c2.pk), str(c3.pk)], actor=brand_user)
        self.assertEqual(len(result["created"]), 2)
        self.assertEqual(len(result["skipped"]), 1)
        self.assertEqual(result["skipped"][0]["reason"], "capacity_reached")
        result2 = part6_services.bulk_invite_participants(campaign=campaign, creator_ids=[str(c1.pk)], actor=brand_user)
        self.assertEqual(len(result2["created"]), 0)
        self.assertEqual(len(result2["skipped"]), 1)
        self.assertEqual(result2["skipped"][0]["reason"], "already_participant")


class SubscriptionTests(TestCase):
    def test_platform_fee_percentage_and_fixed(self):
        PlatformFeeRule.objects.create(fee_type="campaign_creation", fee_model="percentage", rate=Decimal("0.10"), currency="NGN")
        fee = subscription_services.compute_platform_fee(amount=Decimal("1000.00"), fee_type="campaign_creation", currency="NGN")
        self.assertEqual(fee, Decimal("100.00"))
        PlatformFeeRule.objects.filter(fee_type="campaign_creation").update(fee_model="fixed", fixed_amount=Decimal("50.00"))
        fee2 = subscription_services.compute_platform_fee(amount=Decimal("1000.00"), fee_type="campaign_creation", currency="NGN")
        self.assertEqual(fee2, Decimal("50.00"))

    def test_no_rule_returns_zero(self):
        fee = subscription_services.compute_platform_fee(amount=Decimal("1000.00"), fee_type="licensing", currency="NGN")
        self.assertEqual(fee, Decimal("0.00"))

    def test_create_subscription_and_entitlement(self):
        brand_user, brand = _brand()
        plan = SubscriptionPlan.objects.create(name="Pro", audience="brand", billing_interval="monthly", price=Decimal("1000.00"), features={"campaign_limit": 10})
        sub = subscription_services.create_subscription(plan=plan, user=brand_user, brand=brand, actor=brand_user)
        self.assertEqual(sub.status, Subscription.Status.ACTIVE)
        allowed, reason = subscription_services.check_entitlement(user=brand_user, brand=brand, feature="campaign_limit")
        self.assertTrue(allowed)
        from apps.campaigns import services as cs
        for i in range(10):
            cs.create_campaign(brand=brand, actor=brand_user, title=f"Campaign {i}", platforms=["tiktok"])
        allowed2, reason2 = subscription_services.check_entitlement(user=brand_user, brand=brand, feature="campaign_limit")
        self.assertFalse(allowed2)
        self.assertIn("campaign_limit_exceeded", reason2)

    def test_cancel_subscription(self):
        brand_user, brand = _brand()
        plan = SubscriptionPlan.objects.create(name="Cancel", audience="brand", billing_interval="monthly", price=Decimal("100.00"))
        sub = subscription_services.create_subscription(plan=plan, user=brand_user, brand=brand, actor=brand_user)
        subscription_services.cancel_subscription(subscription=sub, actor=brand_user, reason="test")
        sub.refresh_from_db()
        self.assertEqual(sub.status, Subscription.Status.CANCELLED)
        self.assertIsNotNone(sub.cancelled_at)


class WorkflowTests(TestCase):
    def _full_campaign(self, brand_user, brand):
        campaign = _campaign(brand, brand_user, max_capacity=1)
        campaign.status = Campaign.Status.PUBLISHED
        campaign.save(update_fields=["status", "updated_at"])
        _, creator = _creator(email="wf-creator@example.test")
        reservation = Reservation.objects.create(campaign=campaign, creator=creator, status=Reservation.Status.ACTIVE)
        Participant.objects.create(campaign=campaign, creator=creator, reservation=reservation, status=Participant.Status.RESERVED)
        return campaign

    def test_capacity_full_rule_completes_campaign_once(self):
        brand_user, brand = _brand()
        campaign = self._full_campaign(brand_user, brand)
        rule = WorkflowRule.objects.create(
            name="auto-complete full campaigns",
            trigger=WorkflowRule.Trigger.CAMPAIGN_CAPACITY_FULL,
            applies_to=WorkflowRule.AppliesTo.CAMPAIGN,
            conditions={},
            actions=[{"type": "complete_campaign", "params": {}}],
            is_active=True,
            created_by=brand_user,
        )
        result = workflow_services.evaluate_due_rules()
        self.assertEqual(result["executed"], 1)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, Campaign.Status.COMPLETED)
        # Idempotent: re-running does not re-execute the same action on the same target.
        result2 = workflow_services.evaluate_due_rules()
        self.assertEqual(result2["executed"], 0)
        self.assertTrue(
            WorkflowExecutionLog.objects.filter(rule=rule, action="complete_campaign", status="succeeded").count() == 1
        )

    def test_campaign_end_passed_rule_completes(self):
        brand_user, brand = _brand()
        campaign = _campaign(brand, brand_user, max_capacity=1)
        campaign.status = Campaign.Status.PUBLISHED
        campaign.ends_at = timezone.now() - timedelta(hours=2)
        campaign.save(update_fields=["status", "ends_at", "updated_at"])
        rule = WorkflowRule.objects.create(
            name="complete ended campaigns",
            trigger=WorkflowRule.Trigger.CAMPAIGN_END_PASSED,
            applies_to=WorkflowRule.AppliesTo.CAMPAIGN,
            conditions={"hours_past_end": 0},
            actions=[{"type": "complete_campaign", "params": {}}],
            is_active=True,
            created_by=brand_user,
        )
        result = workflow_services.evaluate_due_rules()
        self.assertEqual(result["executed"], 1)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, Campaign.Status.COMPLETED)

    def test_submission_stale_rule_reviews(self):
        brand_user, brand = _brand()
        _, creator = _creator()
        campaign = _campaign(brand, brand_user, max_capacity=1)
        campaign.status = Campaign.Status.PUBLISHED
        campaign.save(update_fields=["status", "updated_at"])
        reservation = Reservation.objects.create(campaign=campaign, creator=creator, status=Reservation.Status.ACTIVE)
        participant = Participant.objects.create(campaign=campaign, creator=creator, reservation=reservation, status=Participant.Status.RESERVED)
        deliverable = Deliverable.objects.create(participant=participant, campaign=campaign, creator=creator, title="Deliverable")
        old = timezone.now() - timedelta(hours=48)
        submission = Submission.objects.create(
            participant=participant, deliverable=deliverable, campaign=campaign, creator=creator,
            status=Submission.Status.SUBMITTED, description="d",
        )
        # auto_now_add overrides submitted_at on create; pin it via SQL update for the stale test.
        Submission.objects.filter(pk=submission.pk).update(submitted_at=old)
        submission.refresh_from_db()
        rule = WorkflowRule.objects.create(
            name="auto-review stale submissions",
            trigger=WorkflowRule.Trigger.SUBMISSION_STALE_UNREVIEWED,
            applies_to=WorkflowRule.AppliesTo.SUBMISSION,
            conditions={"hours_stale": 24},
            actions=[{"type": "review_submission", "params": {"decision": "approved"}}],
            is_active=True,
            created_by=brand_user,
        )
        result = workflow_services.evaluate_due_rules()
        self.assertEqual(result["executed"], 1)
        submission.refresh_from_db()
        self.assertEqual(submission.status, Submission.Status.APPROVED)

    def test_inactive_rule_not_evaluated(self):
        brand_user, brand = _brand()
        campaign = self._full_campaign(brand_user, brand)
        WorkflowRule.objects.create(
            name="inactive rule",
            trigger=WorkflowRule.Trigger.CAMPAIGN_CAPACITY_FULL,
            applies_to=WorkflowRule.AppliesTo.CAMPAIGN,
            conditions={},
            actions=[{"type": "complete_campaign", "params": {}}],
            is_active=False,
            created_by=brand_user,
        )
        result = workflow_services.evaluate_due_rules()
        self.assertEqual(result["executed"], 0)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, Campaign.Status.PUBLISHED)


class CreatorGrowthTests(TestCase):
    def test_reputation_recompute_only_for_reviewed(self):
        brand_user, brand = _brand()
        _, creator = _creator()
        campaign = _campaign(brand, brand_user)
        # No reviewed submissions -> score stays None
        from apps.reputation.services import recompute_reputation
        profile = recompute_reputation(creator)
        self.assertIsNone(profile.score)

        result = recompute_all_reputations()
        self.assertEqual(result["updated"], CreatorProfile.objects.count())

    def test_achievement_award_from_real_data(self):
        brand_user, brand = _brand()
        _, creator = _creator()
        campaigns = []
        for i in range(2):
            campaign = _campaign(brand, brand_user, title=f"Achv Campaign {i}")
            reservation = Reservation.objects.create(campaign=campaign, creator=creator, status=Reservation.Status.APPROVED)
            participant = Participant.objects.create(campaign=campaign, creator=creator, reservation=reservation, status=Participant.Status.COMPLETED)
            deliverable = Deliverable.objects.create(participant=participant, campaign=campaign, creator=creator, title=f"D{i}")
            Submission.objects.create(participant=participant, deliverable=deliverable, campaign=campaign, creator=creator, status=Submission.Status.APPROVED)
            campaigns.append(campaign)

        ach = CreatorAchievement.objects.create(
            title="Veteran Creator", description="2 completed campaigns",
            category=CreatorAchievement.Category.CAMPAIGN,
            criteria={"type": "campaign_completion", "count": 2},
            is_active=True,
        )
        awarded = award_achievements_for_creator(creator)
        self.assertEqual(len(awarded), 1)
        self.assertEqual(awarded[0].achievement, ach)
        # Idempotent: re-running awards nothing new
        awarded2 = award_achievements_for_creator(creator)
        self.assertEqual(len(awarded2), 0)


class BrandCRMTests(TestCase):
    def test_crm_pipeline_report(self):
        brand_user, brand = _brand()
        Lead.objects.create(brand=brand, company_name="Lead A", status=Lead.PipelineStage.WON, estimated_value=1000, currency="NGN")
        Lead.objects.create(brand=brand, company_name="Lead B", status=Lead.PipelineStage.LOST, estimated_value=500, currency="NGN")
        Lead.objects.create(brand=brand, company_name="Lead C", status=Lead.PipelineStage.NEGOTIATION, estimated_value=2000, currency="NGN", follow_up_date=timezone.now() - timezone.timedelta(days=1))
        other_brand_user, other_brand = _brand(email="other-crm@example.test")
        Lead.objects.create(brand=other_brand, company_name="Other", status=Lead.PipelineStage.WON, estimated_value=9999, currency="NGN")

        report = crm_services.crm_pipeline_report(brand=brand)
        self.assertEqual(report["leads_total"], 3)
        self.assertEqual(report["won"], 1)
        self.assertEqual(report["lost"], 1)
        self.assertEqual(report["won_value"], "1000.00")
        self.assertEqual(report["open_pipeline_value"], "2000.00")
        self.assertEqual(report["overdue_followups"], 1)
        overdue_lead = Lead.objects.get(brand=brand, company_name="Lead C")
        self.assertIn(str(overdue_lead.pk), report["overdue_lead_ids"])
        # Other brand's lead must not appear
        self.assertNotIn(str(Lead.objects.get(brand=other_brand, company_name="Other").pk), report["overdue_lead_ids"])

    def test_flag_overdue_followups(self):
        brand_user, brand = _brand()
        Lead.objects.create(brand=brand, company_name="Overdue", status=Lead.PipelineStage.NEGOTIATION, estimated_value=100, currency="NGN", follow_up_date=timezone.now() - timezone.timedelta(days=2))
        Lead.objects.create(brand=brand, company_name="Not overdue", status=Lead.PipelineStage.NEW, estimated_value=100, currency="NGN", follow_up_date=timezone.now() + timezone.timedelta(days=2))
        flagged = crm_services.flag_overdue_followups(brand=brand)
        self.assertEqual(len(flagged), 1)


class AIGovernanceTests(TestCase):
    def test_check_limits_no_limits_passes(self):
        _, creator = _creator()
        ai_governance.check_limits(feature="campaign_assistant", user=creator.user)

    def test_record_usage_persists_log(self):
        _, creator = _creator()
        ai_governance.record_usage(
            feature="campaign_assistant", provider="mock", model="mock-v1",
            user=creator.user, input_tokens=10, output_tokens=5,
            estimated_cost_usd=Decimal("0.001"), success=True,
        )
        self.assertEqual(AIUsageLog.objects.filter(feature="campaign_assistant").count(), 1)
        log = AIUsageLog.objects.first()
        self.assertEqual(log.provider, "mock")
        self.assertTrue(log.success)

    def test_enforced_generate_structured_persists_and_returns(self):
        brand_user, brand = _brand()
        resp = ai_governance.enforced_generate_structured(
            system_prompt="You are helpful.", user_prompt="Summarize this campaign.",
            schema={"type": "object", "properties": {"summary": {"type": "string"}}},
            feature="campaign_assistant", user=brand_user,
        )
        self.assertIsNotNone(resp.text)
        self.assertEqual(AIUsageLog.objects.filter(feature="campaign_assistant").count(), 1)
        log = AIUsageLog.objects.get(feature="campaign_assistant")
        self.assertEqual(log.user, brand_user)
        self.assertTrue(log.success)

    def test_daily_call_limit_exceeded(self):
        AIUsageLimit.objects.create(scope="platform", feature="campaign_assistant", daily_calls_limit=1)
        ai_governance.record_usage(feature="campaign_assistant", provider="mock", model="m", input_tokens=1, output_tokens=1, estimated_cost_usd=0, user=None)
        with self.assertRaises(AIRateLimited):
            ai_governance.check_limits(feature="campaign_assistant", user=None)

    def test_monthly_cost_budget_exceeded(self):
        AIUsageLimit.objects.create(scope="platform", feature="content_assist", monthly_cost_limit_usd=Decimal("5.00"))
        ai_governance.record_usage(feature="content_assist", provider="mock", model="m", input_tokens=1, output_tokens=1, estimated_cost_usd=Decimal("10.00"), user=None)
        with self.assertRaises(AIBudgetExceeded):
            ai_governance.check_limits(feature="content_assist", user=None)



