from rest_framework import serializers
from apps.accounts.models import User
from apps.brands.models import BrandInvitation, BrandMembership, BrandProfile
from apps.campaigns.models import Campaign, CampaignVersion
from apps.content_marketplace.models import ContentListing
from apps.creators.models import CreatorProfile
from apps.crm.models import Contact, Lead, LeadActivity
from apps.disputes.models import Dispute
from apps.invoices.models import Invoice, InvoiceLineItem, ManualPaymentRecord
from apps.licensing.models import LicensingAgreement, LicensingOffer, LicensingRequest
from apps.messaging.models import Conversation, Message
from apps.notifications.models import Notification
from apps.proposals.models import Proposal, ProposalLineItem
from apps.reservations.models import Participant, Reservation, WaitlistEntry
from apps.deliverables.models import Deliverable
from apps.social_accounts.models import SocialAccount
from apps.submissions.models import MetricSnapshot, Submission
from apps.reservations.services import capacity_info


class UserSummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "email", "role", "email_verified"]
        read_only_fields = fields


class CreatorProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = CreatorProfile
        fields = ["id", "user", "display_name", "niche", "bio", "country", "city", "profile_image", "categories", "languages", "platforms", "content_preferences", "portfolio_links", "media_kit", "contact_preferences", "is_public", "profile_complete", "created_at", "updated_at"]
        read_only_fields = ["id", "user", "profile_complete", "created_at", "updated_at"]


class SocialAccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = SocialAccount
        fields = ["id", "creator", "platform", "handle", "display_name", "avatar_url", "profile_url", "connection_state", "granted_scopes", "last_sync_at", "ownership_confirmed", "ownership_method", "consent_version", "consented_at", "disconnected_at", "verification_status", "verification_method", "verified_at", "created_at", "updated_at"]
        read_only_fields = ["id", "creator", "connection_state", "granted_scopes", "last_sync_at", "ownership_confirmed", "ownership_method", "consent_version", "consented_at", "disconnected_at", "verification_status", "verification_method", "verified_at", "created_at", "updated_at"]


class BrandProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = BrandProfile
        fields = ["id", "user", "company_name", "website", "industry", "country", "slug", "billing_email", "billing_address", "logo_url", "settings", "created_at", "updated_at"]
        read_only_fields = ["id", "user", "slug", "created_at", "updated_at"]


class BrandMembershipSerializer(serializers.ModelSerializer):
    class Meta:
        model = BrandMembership
        fields = ["id", "brand", "user", "role", "status", "joined_at"]
        read_only_fields = ["id", "brand", "joined_at"]


class CampaignVersionSerializer(serializers.ModelSerializer):
    class Meta:
        model = CampaignVersion
        fields = ["id", "campaign", "version_no", "terms_version_label", "snapshot", "created_at"]
        read_only_fields = fields


class CampaignSerializer(serializers.ModelSerializer):
    capacity = serializers.SerializerMethodField()
    available_capacity = serializers.SerializerMethodField()

    class Meta:
        model = Campaign
        fields = ["id", "brand", "created_by", "title", "slug", "public_reference", "description", "objective", "campaign_type", "target_audience", "platforms", "creator_categories", "brief", "content_guidelines", "required_deliverables", "prohibited_content", "brand_safety_rules", "total_budget", "currency", "max_capacity", "reward_per_creator", "reward_structure", "minimum_views", "minimum_likes", "minimum_comments", "minimum_shares", "additional_requirements", "application_opens", "application_closes", "submission_deadline", "starts_at", "ends_at", "review_policy", "status", "terms_version_label", "current_version", "reservation_hold_hours", "licensing_terms", "capacity", "available_capacity", "created_at", "updated_at"]
        read_only_fields = ["id", "brand", "created_by", "slug", "public_reference", "status", "terms_version_label", "current_version", "created_at", "updated_at", "capacity", "available_capacity"]

    def get_capacity(self, obj):
        return capacity_info(obj)

    def get_available_capacity(self, obj):
        return capacity_info(obj)["available"]


class ReservationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Reservation
        fields = ["id", "campaign", "creator", "status", "reserved_at", "expires_at", "terms_version", "terms_snapshot", "eligibility_snapshot", "release_reason", "created_at", "updated_at"]
        read_only_fields = ["id", "creator", "status", "reserved_at", "expires_at", "terms_version", "terms_snapshot", "eligibility_snapshot", "release_reason", "created_at", "updated_at"]


class ParticipantSerializer(serializers.ModelSerializer):
    class Meta:
        model = Participant
        fields = ["id", "campaign", "creator", "reservation", "status", "terms_snapshot", "terms_version", "joined_at", "submission_deadline_snapshot", "updated_at"]
        read_only_fields = fields


class WaitlistSerializer(serializers.ModelSerializer):
    class Meta:
        model = WaitlistEntry
        fields = ["id", "campaign", "creator", "position", "status", "created_at"]
        read_only_fields = fields


class DeliverableSerializer(serializers.ModelSerializer):
    class Meta:
        model = Deliverable
        fields = ["id", "participant", "campaign", "creator", "title", "deliverable_type", "description", "platform", "due_date", "instructions", "status", "revision_count", "review_history", "approval_reason", "rejection_reason", "attachment_url", "created_at", "updated_at"]
        read_only_fields = ["id", "campaign", "creator", "status", "revision_count", "review_history", "approval_reason", "rejection_reason", "created_at", "updated_at"]


class SubmissionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Submission
        fields = ["id", "participant", "deliverable", "campaign", "creator", "url", "file_reference", "platform", "caption", "description", "status", "submitted_at", "reviewed_at", "review_history", "feedback", "rejection_reason", "created_at", "updated_at"]
        read_only_fields = ["id", "campaign", "creator", "status", "submitted_at", "reviewed_at", "review_history", "feedback", "rejection_reason", "created_at", "updated_at"]


class MetricSnapshotSerializer(serializers.ModelSerializer):
    class Meta:
        model = MetricSnapshot
        fields = ["id", "participant", "submission", "campaign", "creator", "platform", "external_content_reference", "views", "likes", "comments", "shares", "extra_metrics", "source", "verification_status", "collection_method", "unavailable_reason", "observed_at", "created_at"]
        read_only_fields = ["id", "campaign", "creator", "source", "verification_status", "collection_method", "created_at"]


class ContentListingSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContentListing
        fields = ["id", "creator", "title", "description", "preview_reference", "published_url", "category", "niche", "platforms", "caption", "hashtags", "performance_summary", "asking_price", "currency", "status", "is_available", "licensing_options", "rights_declaration", "rights_declared_at", "review_reason", "created_at", "updated_at"]
        read_only_fields = ["id", "creator", "status", "rights_declared_at", "review_reason", "created_at", "updated_at"]


class LicensingOfferSerializer(serializers.ModelSerializer):
    class Meta:
        model = LicensingOffer
        fields = ["id", "request", "offered_by", "proposed_price", "currency", "terms", "message", "created_at"]
        read_only_fields = fields


class LicensingAgreementSerializer(serializers.ModelSerializer):
    class Meta:
        model = LicensingAgreement
        fields = ["id", "request", "snapshot", "accepted_by_brand", "accepted_by_creator", "is_ip_transfer", "created_at"]
        read_only_fields = fields


class LicensingRequestSerializer(serializers.ModelSerializer):
    agreement = LicensingAgreementSerializer(read_only=True)

    class Meta:
        model = LicensingRequest
        fields = ["id", "listing", "creator", "brand", "requested_by", "usage_type", "platforms", "territory", "duration_days", "start_date", "expiry_date", "editing_permissions", "exclusivity", "paid_advertising_permission", "creator_authorized_ad_permission", "organic_reposting_permission", "renewal_terms", "takedown_conditions", "proposed_price", "currency", "status", "negotiation_history", "payment_confirmed", "agreement", "created_at", "updated_at"]
        read_only_fields = ["id", "creator", "brand", "requested_by", "status", "negotiation_history", "payment_confirmed", "created_at", "updated_at"]


class LeadSerializer(serializers.ModelSerializer):
    class Meta:
        model = Lead
        fields = ["id", "brand", "company_name", "website", "industry", "lead_source", "assigned_to", "status", "estimated_value", "currency", "notes", "follow_up_date", "tags", "is_client", "converted_at", "created_at", "updated_at"]
        read_only_fields = ["id", "brand", "is_client", "converted_at", "created_at", "updated_at"]


class ContactSerializer(serializers.ModelSerializer):
    class Meta:
        model = Contact
        fields = ["id", "brand", "lead", "name", "email", "phone", "title", "notes", "created_at", "updated_at"]
        read_only_fields = ["id", "brand", "created_at", "updated_at"]


class LeadActivitySerializer(serializers.ModelSerializer):
    class Meta:
        model = LeadActivity
        fields = ["id", "brand", "lead", "actor", "activity_type", "description", "activity_at", "follow_up_date"]
        read_only_fields = ["id", "brand", "actor", "activity_at"]


class ProposalLineItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProposalLineItem
        fields = ["id", "description", "quantity", "unit_price"]


class ProposalSerializer(serializers.ModelSerializer):
    line_items = ProposalLineItemSerializer(many=True, required=False)
    subtotal = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    total = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)

    class Meta:
        model = Proposal
        fields = ["id", "brand", "lead", "contact", "reference", "title", "objectives", "strategy", "creator_quantity", "deliverables_summary", "platforms", "duration", "currency", "tax_rate", "terms", "valid_until", "status", "preparer", "converted_campaign", "line_items", "subtotal", "total", "created_at", "updated_at"]
        read_only_fields = ["id", "brand", "reference", "status", "preparer", "converted_campaign", "created_at", "updated_at"]


class InvoiceLineItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = InvoiceLineItem
        fields = ["id", "description", "quantity", "unit_price", "currency"]


class ManualPaymentRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = ManualPaymentRecord
        fields = ["id", "invoice", "amount", "currency", "recorded_by", "recorded_at", "reference", "note", "is_provider_confirmed"]
        read_only_fields = ["id", "invoice", "recorded_by", "recorded_at", "is_provider_confirmed"]


class InvoiceSerializer(serializers.ModelSerializer):
    line_items = InvoiceLineItemSerializer(many=True, required=False)
    subtotal = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    total = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    amount_paid = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    outstanding_balance = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)

    class Meta:
        model = Invoice
        fields = ["id", "brand", "client_name", "contact", "lead", "invoice_number", "issue_date", "due_date", "currency", "discount", "tax_rate", "status", "notes", "terms", "proposal", "campaign", "line_items", "subtotal", "total", "amount_paid", "outstanding_balance", "created_at", "updated_at"]
        read_only_fields = ["id", "brand", "invoice_number", "status", "created_at", "updated_at"]


class ConversationSerializer(serializers.ModelSerializer):
    participants = serializers.SerializerMethodField()

    class Meta:
        model = Conversation
        fields = ["id", "subject", "campaign", "proposal", "licensing_request", "participants", "created_at", "updated_at", "last_message_at"]
        read_only_fields = fields

    def get_participants(self, obj):
        return list(obj.participants.values_list("user_id", flat=True))


class MessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = Message
        fields = ["id", "conversation", "sender", "body", "attachment_reference", "created_at"]
        read_only_fields = ["id", "conversation", "sender", "created_at"]


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ["id", "recipient", "notification_type", "title", "body", "related_type", "related_id", "is_read", "read_at", "email_status", "created_at"]
        read_only_fields = ["id", "recipient", "notification_type", "title", "body", "related_type", "related_id", "email_status", "created_at"]


class DisputeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Dispute
        fields = ["id", "category", "related_type", "related_id", "opened_by", "respondent", "description", "evidence_references", "status", "assigned_reviewer", "decision", "decision_reason", "created_at", "updated_at", "resolved_at"]
        read_only_fields = ["id", "opened_by", "status", "assigned_reviewer", "decision", "decision_reason", "resolved_at", "created_at", "updated_at"]


from apps.verification.models import ContentVerification, SocialVerificationRequest
from apps.fraud_detection.models import FraudAssessment, FraudSignal
from apps.reputation.models import ReputationProfile
from apps.analytics.models import PerformanceSnapshot


class SocialVerificationRequestSerializer(serializers.ModelSerializer):
    class Meta:
        model = SocialVerificationRequest
        fields = ["id", "social_account", "creator", "method", "evidence_url", "evidence_note", "status", "review_reason", "reviewed_by", "reviewed_at", "created_at", "updated_at"]
        read_only_fields = ["id", "creator", "method", "status", "review_reason", "reviewed_by", "reviewed_at", "created_at", "updated_at"]


class ContentVerificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContentVerification
        fields = ["id", "submission", "campaign", "creator", "status", "checks", "ai_provider", "ai_status", "ai_findings", "reviewed_by", "reviewed_at", "review_note", "created_at", "updated_at"]
        read_only_fields = fields


class FraudSignalSerializer(serializers.ModelSerializer):
    class Meta:
        model = FraudSignal
        fields = ["id", "signal_type", "severity", "detail", "evidence", "created_at"]
        read_only_fields = fields


class FraudAssessmentSerializer(serializers.ModelSerializer):
    signals = FraudSignalSerializer(many=True, read_only=True)

    class Meta:
        model = FraudAssessment
        fields = ["id", "subject_type", "subject_id", "creator", "campaign", "submission", "score", "level", "status", "signals", "reviewed_by", "reviewed_at", "review_note", "created_at", "updated_at"]
        read_only_fields = fields


class ReputationProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReputationProfile
        fields = ["id", "creator", "score", "completed_campaigns", "approved_submissions", "rejected_submissions", "revision_requests", "total_reviews", "on_time_rate", "rating_average", "rating_count", "updated_at"]
        read_only_fields = fields


class PerformanceSnapshotSerializer(serializers.ModelSerializer):
    class Meta:
        model = PerformanceSnapshot
        fields = ["id", "campaign", "creator", "snapshot_date", "views", "likes", "comments", "shares", "participants_count", "qualified_count", "submissions_count", "updated_at"]
        read_only_fields = fields


class CampaignAnalyticsSerializer(serializers.Serializer):
    campaign_id = serializers.CharField()
    participants = serializers.IntegerField()
    qualified = serializers.IntegerField()
    submissions = serializers.IntegerField()
    approved_submissions = serializers.IntegerField()
    views = serializers.IntegerField()
    likes = serializers.IntegerField()
    comments = serializers.IntegerField()
    shares = serializers.IntegerField()
    minimums = serializers.DictField(required=False)
    note = serializers.CharField(required=False)


class CreatorAnalyticsSerializer(serializers.Serializer):
    creator_id = serializers.CharField()
    campaigns = serializers.IntegerField()
    qualified = serializers.IntegerField()
    submissions = serializers.IntegerField()
    approved_submissions = serializers.IntegerField()
    views = serializers.IntegerField()
    likes = serializers.IntegerField()
    comments = serializers.IntegerField()
    shares = serializers.IntegerField()


from apps.payments.models import PaymentTransaction, Payout
from apps.finance.models import LedgerAccount, LedgerEntry
from apps.wallet.models import Wallet, WalletTransaction
from apps.partnerships.models import Partnership, Document, DocumentSignature


class PaymentTransactionSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentTransaction
        fields = ["id", "invoice", "licensing_request", "reference", "amount", "currency", "status", "provider_reference", "provider_response", "recorded_by", "created_at", "updated_at"]
        read_only_fields = fields


class PayoutSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payout
        fields = ["id", "creator", "campaign", "amount", "currency", "status", "provider_reference", "provider_response", "requested_at", "paid_at", "metadata"]
        read_only_fields = fields


class LedgerAccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = LedgerAccount
        fields = ["id", "name", "type", "code", "description"]
        read_only_fields = fields


class LedgerEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = LedgerEntry
        fields = ["id", "entry_group", "account", "amount", "is_debit", "description", "reference_type", "reference_id", "created_by", "created_at"]
        read_only_fields = fields


class WalletSerializer(serializers.ModelSerializer):
    class Meta:
        model = Wallet
        fields = ["id", "creator", "balance", "currency", "updated_at", "created_at"]
        read_only_fields = fields


class WalletTransactionSerializer(serializers.ModelSerializer):
    class Meta:
        model = WalletTransaction
        fields = ["id", "wallet", "payout", "type", "amount", "balance_after", "description", "created_at"]
        read_only_fields = fields


class PartnershipSerializer(serializers.ModelSerializer):
    class Meta:
        model = Partnership
        fields = ["id", "brand", "creator", "campaign", "title", "scope", "platforms", "territory", "duration_days", "fee", "currency", "status", "signature_document", "signed_at", "expires_at", "created_at", "updated_at"]
        read_only_fields = fields


class DocumentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Document
        fields = ["id", "title", "reference", "parties", "document_url", "status", "signature_provider", "provider_reference", "signed_by", "signed_at", "created_by", "created_at", "updated_at"]
        read_only_fields = fields


class DocumentSignatureSerializer(serializers.ModelSerializer):
    class Meta:
        model = DocumentSignature
        fields = ["id", "document", "user", "signed_at", "signature_method", "provider_reference"]
        read_only_fields = fields
