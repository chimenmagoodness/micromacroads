"""Part 6 API views: advanced analytics, AI assistants, templates/recurring, subscriptions, governance."""
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.ai import services as ai_services
from apps.analytics import services as analytics_services
from apps.api.permissions import IsActiveNotSuspended, IsStaffOrAdmin
from apps.brands.permissions import accessible_brands, has_brand_permission
from apps.campaigns.models import Campaign, CampaignTemplate, RecurringCampaignSchedule
from apps.campaigns import part6_services
from apps.campaigns import services as campaign_services
from apps.creators.models import CreatorProfile
from apps.subscription.models import PlatformFeeRule, Subscription, SubscriptionPlan
from apps.subscription import services as subscription_services
from apps.analytics.models import AnalyticsCache, ReportRequest
from apps.audit.models import AuditEvent


class _StarSerializer(serializers.Serializer):
    pass


class AnalyticsOverviewSerializer(_StarSerializer):
    pass


class CampaignTemplateSerializer(serializers.ModelSerializer):
    class Meta:
        model = CampaignTemplate
        fields = ["id", "name", "description", "category", "config", "is_active", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]


class RecurringCampaignScheduleSerializer(serializers.ModelSerializer):
    class Meta:
        model = RecurringCampaignSchedule
        fields = ["id", "template", "name", "frequency", "start_date", "end_date", "max_occurrences",
                  "campaign_config", "is_active", "next_run_at", "last_occurrence_index", "last_run_at",
                  "created_at", "updated_at"]
        read_only_fields = ["id", "next_run_at", "last_occurrence_index", "last_run_at", "created_at", "updated_at"]


class SubscriptionPlanSerializer(serializers.ModelSerializer):
    class Meta:
        model = SubscriptionPlan
        fields = ["id", "name", "audience", "billing_interval", "price", "currency", "features",
                  "trial_days", "is_active", "status", "description", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]


class SubscriptionSerializer(serializers.ModelSerializer):
    plan_name = serializers.CharField(source="plan.name", read_only=True)
    class Meta:
        model = Subscription
        fields = ["id", "plan", "plan_name", "status", "trial_start", "trial_end",
                  "current_period_start", "current_period_end", "cancel_at_period_end",
                  "auto_renew", "provider_reference", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]


class PlatformFeeRuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = PlatformFeeRule
        fields = ["id", "fee_type", "fee_model", "rate", "fixed_amount", "currency", "campaign_type",
                  "is_active", "effective_to", "description"]
        read_only_fields = ["id", "effective_from", "created_at", "updated_at"]


class AdvancedCreatorAnalyticsViewSet(viewsets.ViewSet):
    permission_classes = [IsActiveNotSuspended]

    def _get_creator(self, request, pk=None):
        u = request.user
        creator = CreatorProfile.objects.filter(pk=pk).first() if pk else None
        if pk is None:
            creator = CreatorProfile.objects.filter(user=u).first()
        if not creator:
            raise ValidationError("Creator profile not found.")
        if creator.user_id != u.pk and not (u.is_superuser or getattr(u, "role", "") in ("admin", "staff")) and not creator.is_public:
            raise PermissionDenied("No access to this creator analytics.")
        return creator

    @action(detail=False, methods=["get"], url_path="overview")
    def overview(self, request):
        creator = self._get_creator(request, request.query_params.get("creator"))
        date_from = _parse_date(request.query_params.get("from"))
        date_to = _parse_date(request.query_params.get("to"))
        data = analytics_services.creator_analytics_overview(creator=creator, date_from=date_from, date_to=date_to)
        return Response(data)

    @action(detail=False, methods=["get"], url_path="trends")
    def trends(self, request):
        creator = self._get_creator(request, request.query_params.get("creator"))
        date_from = _parse_date(request.query_params.get("from")) or (timezone.localdate() - timedelta(days=30))
        date_to = _parse_date(request.query_params.get("to"))
        platform = request.query_params.get("platform")
        data = analytics_services.creator_analytics_trends(creator=creator, date_from=date_from, date_to=date_to, platform=platform)
        return Response(data)

    @action(detail=False, methods=["get"], url_path="insights")
    def insights(self, request):
        creator = self._get_creator(request, request.query_params.get("creator"))
        date_from = _parse_date(request.query_params.get("from"))
        date_to = _parse_date(request.query_params.get("to"))
        return Response(analytics_services.creator_insights(creator=creator, date_from=date_from, date_to=date_to))


class BrandAnalyticsViewSet(viewsets.ViewSet):
    permission_classes = [IsActiveNotSuspended]

    def _get_brand(self, request):
        brand_id = request.query_params.get("brand") or request.data.get("brand")
        brand = None
        if brand_id:
            brand = BrandProfile.objects.filter(pk=brand_id).first()
        if brand is None:
            brand = accessible_brands(request.user).first()
        if brand is None:
            raise ValidationError("No brand organization for this user.")
        if not (request.user.is_superuser or getattr(request.user, "role", "") in ("admin", "staff") or has_brand_permission(request.user, brand, "campaigns")):
            raise PermissionDenied("No access to this brand analytics.")
        return brand

    @action(detail=False, methods=["get"], url_path="overview")
    def overview(self, request):
        brand = self._get_brand(request)
        date_from = _parse_date(request.query_params.get("from"))
        date_to = _parse_date(request.query_params.get("to"))
        return Response(analytics_services.brand_analytics_overview(brand=brand, date_from=date_from, date_to=date_to))

    @action(detail=False, methods=["get"], url_path="campaign")
    def campaign(self, request):
        brand = self._get_brand(request)
        campaign_id = request.query_params.get("campaign")
        campaign = Campaign.objects.filter(pk=campaign_id, brand=brand).first()
        if not campaign:
            raise ValidationError("Campaign not found for this brand.")
        return Response(analytics_services.brand_campaign_analytics(campaign=campaign))

    @action(detail=False, methods=["post"], url_path="compare")
    def compare(self, request):
        brand = self._get_brand(request)
        ids = request.data.get("campaign_ids") or []
        campaigns = Campaign.objects.filter(pk__in=ids, brand=brand)
        if not campaigns.exists():
            return Response({"error": "No campaigns found for this brand."}, status=400)
        date_from = _parse_date(request.data.get("from"))
        date_to = _parse_date(request.data.get("to"))
        rows = []
        for c in campaigns:
            row = analytics_services.brand_campaign_analytics(campaign=c, date_from=date_from, date_to=date_to)
            row["budget"] = float(c.total_budget or 0)
            rows.append(row)
        return Response({"campaigns": rows})


class PlatformAdminIntelligenceViewSet(viewsets.ViewSet):
    permission_classes = [IsStaffOrAdmin]

    @action(detail=False, methods=["get"], url_path="intelligence")
    def intelligence(self, request):
        date_from = _parse_date(request.query_params.get("from"))
        date_to = _parse_date(request.query_params.get("to"))
        return Response(analytics_services.platform_admin_intelligence(date_from=date_from, date_to=date_to))


class AIAssistantViewSet(viewsets.ViewSet):
    permission_classes = [IsActiveNotSuspended]

    @action(detail=False, methods=["post"], url_path="campaign-assistant")
    def campaign_assistant(self, request):
        campaign_id = request.data.get("campaign_id")
        if not campaign_id:
            raise ValidationError("campaign_id is required.")
        result = ai_services.campaign_assistant(campaign_id=campaign_id, user=request.user, brand=request.data.get("brand"), creator=request.data.get("creator"), prompt=request.data.get("prompt", ""))
        return Response(result)

    @action(detail=False, methods=["post"], url_path="creator-discovery")
    def creator_discovery(self, request):
        result = ai_services.creator_discovery(
            user=request.user, brand=request.data.get("brand"), creator=request.data.get("creator"),
            platforms=request.data.get("platforms"), categories=request.data.get("categories"),
            min_followers=request.data.get("min_followers"), max_results=request.data.get("max_results", 50),
            page=request.data.get("page", 1), page_size=request.data.get("page_size", 20),
            sort=request.data.get("sort", "relevance"),
        )
        return Response(result)

    @action(detail=False, methods=["post"], url_path="performance-analyst")
    def performance_analyst(self, request):
        result = ai_services.performance_analyst(
            creator_id=request.data.get("creator_id"), campaign_id=request.data.get("campaign_id"),
            user=request.user, date_from=_parse_date(request.data.get("from")), date_to=_parse_date(request.data.get("to")),
        )
        return Response(result)

    @action(detail=False, methods=["post"], url_path="content-assistance")
    def content_assistance(self, request):
        submission_id = request.data.get("submission_id")
        if not submission_id:
            raise ValidationError("submission_id is required.")
        result = ai_services.content_assistance(submission_id=submission_id, user=request.user, mode=request.data.get("mode", "guidance"), brand=request.data.get("brand"), creator=request.data.get("creator"), prompt=request.data.get("prompt", ""))
        return Response(result)

    @action(detail=False, methods=["get"], url_path="subscription-recommendations")
    def subscription_recommendations(self, request):
        brand = accessible_brands(request.user).first()
        creator = CreatorProfile.objects.filter(user=request.user).first()
        result = ai_services.subscription_recommendations(user=request.user, brand=brand, creator=creator)
        return Response(result)


class CampaignTemplateViewSet(viewsets.ModelViewSet):
    serializer_class = CampaignTemplateSerializer
    permission_classes = [IsActiveNotSuspended]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return CampaignTemplate.objects.none()
        u = self.request.user
        if u.is_superuser or getattr(u, "role", "") in ("admin", "staff"):
            return CampaignTemplate.objects.all()
        return CampaignTemplate.objects.filter(brand__in=accessible_brands(u))

    def perform_create(self, serializer):
        brand = accessible_brands(self.request.user).first()
        if brand is None:
            raise ValidationError("No brand organization for this user.")
        serializer.save(brand=brand, created_by=self.request.user)

    @action(detail=True, methods=["post"], url_path="use")
    def use(self, request, pk=None):
        template = self.get_object()
        overrides = request.data.get("overrides") or {}
        campaign = part6_services.create_campaign_from_template(
            brand=template.brand, template=template, title=request.data.get("title"),
            overrides=overrides, actor=request.user, status=request.data.get("status"),
        )
        return Response({"campaign_id": str(campaign.pk), "campaign_public_reference": campaign.public_reference}, status=201)


class RecurringCampaignScheduleViewSet(viewsets.ModelViewSet):
    serializer_class = RecurringCampaignScheduleSerializer
    permission_classes = [IsActiveNotSuspended]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return RecurringCampaignSchedule.objects.none()
        u = self.request.user
        if u.is_superuser or getattr(u, "role", "") in ("admin", "staff"):
            return RecurringCampaignSchedule.objects.all()
        return RecurringCampaignSchedule.objects.filter(brand__in=accessible_brands(u))

    def perform_create(self, serializer):
        brand = accessible_brands(self.request.user).first()
        if brand is None:
            raise ValidationError("No brand organization for this user.")
        validated = serializer.validated_data
        if not validated.get("next_run_at"):
            validated["next_run_at"] = timezone.now()
        serializer.save(brand=brand)

    @action(detail=False, methods=["post"], url_path="run-due")
    def run_due(self, request):
        campaigns = part6_services.run_due_recurring_schedules(actor=request.user)
        return Response({"created": [str(c.pk) for c in campaigns], "count": len(campaigns)})


class SubscriptionPlanViewSet(viewsets.ModelViewSet):
    serializer_class = SubscriptionPlanSerializer
    permission_classes = [IsActiveNotSuspended]

    def get_queryset(self):
        qs = SubscriptionPlan.objects.filter(is_active=True, status="active")
        u = self.request.user
        if not (u.is_superuser or getattr(u, "role", "") in ("admin", "staff")):
            # Public catalog: all active plans; audience filtering is client-side.
            pass
        return qs

    def perform_create(self, serializer):
        if not (self.request.user.is_superuser or getattr(self.request.user, "role", "") in ("admin", "staff")):
            raise PermissionDenied("Only staff/admin can create plans.")
        serializer.save(created_by=self.request.user)


class SubscriptionViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = SubscriptionSerializer
    permission_classes = [IsActiveNotSuspended]

    def get_queryset(self):
        u = self.request.user
        if u.is_superuser or getattr(u, "role", "") in ("admin", "staff"):
            return Subscription.objects.all()
        return Subscription.objects.filter(user=u)

    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel(self, request, pk=None):
        sub = self.get_object()
        if sub.user_id != request.user.pk and not (request.user.is_superuser or getattr(request.user, "role", "") in ("admin", "staff")):
            raise PermissionDenied("You can only cancel your own subscription.")
        subscription_services.cancel_subscription(subscription=sub, actor=request.user, reason=request.data.get("reason", ""))
        return Response(SubscriptionSerializer(sub).data)

    @action(detail=True, methods=["post"], url_path="renew")
    def renew(self, request, pk=None):
        sub = self.get_object()
        if sub.user_id != request.user.pk and not (request.user.is_superuser or getattr(request.user, "role", "") in ("admin", "staff")):
            raise PermissionDenied("You can only renew your own subscription.")
        txn_id = request.data.get("payment_transaction_id")
        if not txn_id:
            raise ValidationError("payment_transaction_id is required.")
        from apps.payments.models import PaymentTransaction
        txn = PaymentTransaction.objects.filter(pk=txn_id).first()
        if not txn:
            raise ValidationError("Payment transaction not found.")
        subscription_services.renew_subscription(subscription=sub, payment_transaction=txn, actor=request.user)
        return Response(SubscriptionSerializer(sub).data)


class PlatformFeeRuleViewSet(viewsets.ModelViewSet):
    serializer_class = PlatformFeeRuleSerializer
    permission_classes = [IsStaffOrAdmin]
    http_method_names = ["get", "post", "put", "patch", "delete", "head", "options"]

    def get_queryset(self):
        return PlatformFeeRule.objects.all()


def _parse_date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise ValidationError("Invalid date; expected YYYY-MM-DD.")


# Import BrandProfile for _get_brand fallback
from apps.brands.models import BrandProfile  # noqa: E402
