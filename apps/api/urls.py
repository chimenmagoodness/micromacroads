from django.urls import include, path
from rest_framework.routers import DefaultRouter
from . import views, health, part6_views as p6

router = DefaultRouter()
router.register("creator-profiles", views.CreatorProfileViewSet, basename="creator-profiles")
router.register("social-accounts", views.SocialAccountViewSet, basename="social-accounts")
router.register("brands", views.BrandProfileViewSet, basename="brands")
router.register("brand-memberships", views.BrandMembershipViewSet, basename="brand-memberships")
router.register("campaigns", views.CampaignViewSet, basename="campaigns")
router.register("reservations", views.ReservationViewSet, basename="reservations")
router.register("participants", views.ParticipantViewSet, basename="participants")
router.register("deliverables", views.DeliverableViewSet, basename="deliverables")
router.register("submissions", views.SubmissionViewSet, basename="submissions")
router.register("metric-snapshots", views.MetricSnapshotViewSet, basename="metric-snapshots")
router.register("content-listings", views.ContentListingViewSet, basename="content-listings")
router.register("licensing-requests", views.LicensingRequestViewSet, basename="licensing-requests")
router.register("leads", views.LeadViewSet, basename="leads")
router.register("contacts", views.ContactViewSet, basename="contacts")
router.register("lead-activities", views.LeadActivityViewSet, basename="lead-activities")
router.register("proposals", views.ProposalViewSet, basename="proposals")
router.register("invoices", views.InvoiceViewSet, basename="invoices")
router.register("conversations", views.ConversationViewSet, basename="conversations")
router.register("notifications", views.NotificationViewSet, basename="notifications")
router.register("disputes", views.DisputeViewSet, basename="disputes")

router.register("social-verification-requests", views.SocialVerificationRequestViewSet, basename="social-verification-requests")
router.register("content-verifications", views.ContentVerificationViewSet, basename="content-verifications")
router.register("fraud-assessments", views.FraudAssessmentViewSet, basename="fraud-assessments")
router.register("reputation-profiles", views.ReputationProfileViewSet, basename="reputation-profiles")
router.register("performance-snapshots", views.PerformanceSnapshotViewSet, basename="performance-snapshots")
router.register("campaign-analytics", views.CampaignAnalyticsViewSet, basename="campaign-analytics")
router.register("creator-analytics", views.CreatorAnalyticsViewSet, basename="creator-analytics")
# Part 6: advanced analytics, AI assistants, templates, recurring, subscriptions
router.register("advanced-creator-analytics", p6.AdvancedCreatorAnalyticsViewSet, basename="advanced-creator-analytics")
router.register("brand-analytics", p6.BrandAnalyticsViewSet, basename="brand-analytics")
router.register("platform-intelligence", p6.PlatformAdminIntelligenceViewSet, basename="platform-intelligence")
router.register("ai-assistant", p6.AIAssistantViewSet, basename="ai-assistant")
router.register("campaign-templates", p6.CampaignTemplateViewSet, basename="campaign-templates")
router.register("recurring-campaigns", p6.RecurringCampaignScheduleViewSet, basename="recurring-campaigns")
router.register("subscription-plans", p6.SubscriptionPlanViewSet, basename="subscription-plans")
router.register("subscriptions", p6.SubscriptionViewSet, basename="subscriptions")
router.register("platform-fees", p6.PlatformFeeRuleViewSet, basename="platform-fees")

router.register("payment-transactions", views.PaymentTransactionViewSet, basename="payment-transactions")
router.register("payouts", views.PayoutViewSet, basename="payouts")
router.register("ledger-entries", views.LedgerEntryViewSet, basename="ledger-entries")
router.register("wallets", views.WalletViewSet, basename="wallets")
router.register("wallet-transactions", views.WalletTransactionViewSet, basename="wallet-transactions")
router.register("partnerships", views.PartnershipViewSet, basename="partnerships")
router.register("documents", views.DocumentViewSet, basename="documents")
router.register("document-signatures", views.DocumentSignatureViewSet, basename="document-signatures")
router.register("fraud-patterns", views.FraudPatternViewSet, basename="fraud-patterns")

app_name = "api_v1"
urlpatterns = [
    path("", include(router.urls)),
    path("health/", health.health, name="api-health"),
    path("ready/", health.readiness, name="api-readiness"),
]
