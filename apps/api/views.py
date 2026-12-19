from django.core.exceptions import PermissionDenied as DjangoPermissionDenied, ValidationError as DjangoValidationError
from django.db.models import Q
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from apps.accounts.models import User
from apps.brands.models import BrandMembership, BrandProfile
from apps.brands.permissions import accessible_brands, has_brand_permission
from apps.brands.services import ensure_owner_membership, invite_member, accept_invitation
from apps.campaigns.models import Campaign
from apps.campaigns import services as campaign_services
from apps.content_marketplace.models import ContentListing
from apps.content_marketplace import services as market_services
from apps.creators.models import CreatorProfile
from apps.crm.models import Contact, Lead, LeadActivity
from apps.crm import services as crm_services
from apps.deliverables.models import Deliverable
from apps.deliverables import services as deliverable_services
from apps.disputes.models import Dispute
from apps.disputes import services as dispute_services
from apps.invoices.models import Invoice
from apps.invoices import services as invoice_services
from apps.licensing.models import LicensingRequest
from apps.licensing import services as licensing_services
from apps.messaging.models import Conversation, Message
from apps.messaging import services as messaging_services
from apps.notifications.models import Notification
from apps.proposals.models import Proposal
from apps.proposals import services as proposal_services
from apps.reservations.models import Participant, Reservation
from apps.reservations import services as reservation_services
from apps.social_accounts.models import SocialAccount
from apps.social_accounts import oauth_service as social_oauth_service
from apps.submissions.models import MetricSnapshot, Submission
from apps.submissions import services as submission_services
from .permissions import IsActiveNotSuspended, IsCreator, IsBrandUser, IsStaffOrAdmin
from .serializers import *


def _handle(fn):
    try:
        return fn()
    except DjangoPermissionDenied as exc:
        raise PermissionDenied(str(exc))
    except (DjangoValidationError, ValueError) as exc:
        msgs = exc.messages if hasattr(exc, "messages") else [str(exc)]
        raise ValidationError("; ".join(msgs))


def _creator_profile(user):
    profile = CreatorProfile.objects.filter(user=user).first()
    if not profile:
        raise ValidationError("Creator profile required. Complete onboarding first.")
    return profile


def _brand_from_request(request, brand_id=None):
    if brand_id:
        brand = BrandProfile.objects.filter(pk=brand_id).first()
        if not brand:
            raise ValidationError("Brand not found.")
        return brand
    brand = accessible_brands(request.user).first()
    if not brand:
        # Legacy owner profile without membership
        brand = BrandProfile.objects.filter(user=request.user).first()
    if not brand:
        raise ValidationError("No brand organization for this user.")
    return brand


class CreatorProfileViewSet(viewsets.ModelViewSet):
    serializer_class = CreatorProfileSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["is_public", "country", "niche"]
    search_fields = ["display_name", "bio", "niche"]
    ordering_fields = ["created_at", "display_name"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        if self.action == "list":
            return CreatorProfile.objects.filter(is_public=True)
        return CreatorProfile.objects.filter(Q(user=u) | Q(is_public=True))

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)

    def update(self, request, *a, **kw):
        obj = self.get_object()
        if obj.user_id != request.user.pk and not request.user.is_superuser:
            raise PermissionDenied("Creators can edit only their own profiles.")
        return super().update(request, *a, **kw)


class SocialAccountViewSet(viewsets.ModelViewSet):
    serializer_class = SocialAccountSerializer
    permission_classes = [IsCreator]
    filterset_fields = ["platform", "verification_status"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        return SocialAccount.objects.filter(creator__user=self.request.user).order_by("-created_at")

    def perform_create(self, serializer):
        serializer.save(creator=_creator_profile(self.request.user))

    @action(detail=False, methods=["post"])
    def connect(self, request):
        """Start an OAuth connection: returns the provider authorization URL + state."""
        provider = request.data.get("provider")
        redirect_uri = request.data.get("redirect_uri")
        scopes = request.data.get("scopes") or []
        if not provider or not redirect_uri:
            raise ValidationError("provider and redirect_uri are required.")
        url, state = social_oauth_service.build_authorization_url(
            creator=_creator_profile(request.user), provider=provider, redirect_uri=redirect_uri, scopes=tuple(scopes),
        )
        return Response({"authorization_url": url, "state": state, "provider": provider})

    @action(detail=False, methods=["post"])
    def callback(self, request):
        """OAuth callback: validates state, exchanges code, stores encrypted token."""
        state = request.data.get("state")
        code = request.data.get("code")
        redirect_uri = request.data.get("redirect_uri")
        if not state or not code or not redirect_uri:
            raise ValidationError("state, code and redirect_uri are required.")
        account = social_oauth_service.handle_callback(
            state=state, code=code, creator=_creator_profile(request.user), redirect_uri=redirect_uri,
        )
        return Response({"social_account": SocialAccountSerializer(account, context={"request": request}).data})

    @action(detail=True, methods=["post"])
    def disconnect(self, request, pk=None):
        """Revoke (best-effort) and disconnect the account."""
        account = self.get_object()
        social_oauth_service.revoke_and_disconnect(social_account=account, actor=request.user)
        return Response({"status": "disconnected", "social_account": SocialAccountSerializer(account, context={"request": request}).data})

    @action(detail=True, methods=["post"])
    def reauthorize(self, request, pk=None):
        """Refresh the access token using the stored refresh token."""
        account = self.get_object()
        social_oauth_service.refresh_tokens(social_account=account)
        return Response({"status": "refreshed", "social_account": SocialAccountSerializer(account, context={"request": request}).data})


class BrandProfileViewSet(viewsets.ModelViewSet):
    serializer_class = BrandProfileSerializer
    permission_classes = [IsActiveNotSuspended]
    search_fields = ["company_name", "industry"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        if u.is_superuser or u.role == "admin":
            return BrandProfile.objects.all()
        return accessible_brands(u) | BrandProfile.objects.filter(user=u)

    def perform_create(self, serializer):
        brand = serializer.save(user=self.request.user)
        ensure_owner_membership(brand, self.request.user)
        if self.request.user.role != User.Role.BRAND:
            self.request.user.role = User.Role.BRAND
            self.request.user.save(update_fields=["role"])

    def update(self, request, *a, **kw):
        obj = self.get_object()
        if not has_brand_permission(request.user, obj, "manage") and obj.user_id != request.user.pk and not request.user.is_superuser:
            raise PermissionDenied("No permission to edit this brand.")
        return super().update(request, *a, **kw)

    @action(detail=True, methods=["post"], url_path="invite-member")
    def invite_member(self, request, pk=None):
        brand = self.get_object()
        def run():
            inv, raw = invite_member(brand=brand, actor=request.user, email=request.data.get("email", ""), role=request.data.get("role", "member"))
            return Response({"invitation_id": str(inv.pk), "token": raw, "expires_at": inv.expires_at}, status=status.HTTP_201_CREATED)
        return _handle(run)

    @action(detail=False, methods=["post"], url_path="accept-invitation")
    def accept_invitation_action(self, request):
        def run():
            m = accept_invitation(raw_token=request.data.get("token", ""), user=request.user)
            return Response(BrandMembershipSerializer(m).data)
        return _handle(run)


class BrandMembershipViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = BrandMembershipSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["brand", "role", "status"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        brands = accessible_brands(self.request.user)
        return BrandMembership.objects.filter(brand__in=brands)


class CampaignViewSet(viewsets.ModelViewSet):
    serializer_class = CampaignSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["status", "campaign_type", "currency", "brand"]
    search_fields = ["title", "description", "objective", "brief"]
    ordering_fields = ["created_at", "application_closes", "reward_per_creator", "total_budget"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        qs = Campaign.objects.all()
        if u.is_authenticated and (u.is_superuser or u.role in ("admin", "staff")):
            return qs
        brands = accessible_brands(u)
        return qs.filter(Q(status=Campaign.Status.PUBLISHED) | Q(brand__in=brands, brand__user=u) | Q(brand__in=brands))

    def perform_create(self, serializer):
        brand = _brand_from_request(self.request, serializer.validated_data.get("brand_id") or self.request.data.get("brand"))
        def run():
            return campaign_services.create_campaign(brand=brand, actor=self.request.user, **{k: v for k, v in serializer.validated_data.items() if k != "brand"})
        campaign = _handle(run)
        serializer.instance = campaign

    def perform_update(self, serializer):
        data = {k: v for k, v in serializer.validated_data.items() if k not in ("brand",)}
        _handle(lambda: campaign_services.update_campaign(campaign=self.get_object(), actor=self.request.user, **data))
        serializer.instance.refresh_from_db()

    def _act(self, request, pk, fn):
        campaign = self.get_object()
        result = _handle(lambda: fn(campaign=campaign, actor=request.user))
        return Response(CampaignSerializer(result).data)

    @action(detail=True, methods=["post"], url_path="submit-for-review")
    def submit_for_review(self, request, pk=None):
        return self._act(request, pk, campaign_services.submit_for_review)

    @action(detail=True, methods=["post"])
    def publish(self, request, pk=None):
        return self._act(request, pk, campaign_services.publish_campaign)

    @action(detail=True, methods=["post"])
    def pause(self, request, pk=None):
        return self._act(request, pk, campaign_services.pause_campaign)

    @action(detail=True, methods=["post"])
    def resume(self, request, pk=None):
        return self._act(request, pk, campaign_services.resume_campaign)

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        return self._act(request, pk, campaign_services.complete_campaign)

    @action(detail=True, methods=["post"])
    def archive(self, request, pk=None):
        return self._act(request, pk, campaign_services.archive_campaign)


class ReservationViewSet(viewsets.ModelViewSet):
    serializer_class = ReservationSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["status", "campaign", "creator"]
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        if u.is_superuser or u.role in ("admin", "staff"):
            return Reservation.objects.all()
        brands = accessible_brands(u)
        return Reservation.objects.filter(Q(creator__user=u) | Q(campaign__brand__in=brands))

    def create(self, request, *a, **kw):
        campaign_id = request.data.get("campaign")
        campaign = Campaign.objects.filter(pk=campaign_id).first()
        if not campaign:
            raise ValidationError("Campaign not found.")
        profile = _creator_profile(request.user)
        def run():
            r = reservation_services.reserve_campaign(campaign=campaign, creator_profile=profile, actor=request.user, idempotency_key=request.data.get("idempotency_key", ""))
            return Response(ReservationSerializer(r).data, status=status.HTTP_201_CREATED)
        return _handle(run)

    @action(detail=True, methods=["post"])
    def withdraw(self, request, pk=None):
        r = self.get_object()
        result = _handle(lambda: reservation_services.withdraw_reservation(reservation=r, actor=request.user, reason=request.data.get("reason", "")))
        return Response(ReservationSerializer(result).data)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        r = self.get_object()
        result = _handle(lambda: reservation_services.approve_reservation(reservation=r, actor=request.user))
        return Response(ReservationSerializer(result).data)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        r = self.get_object()
        result = _handle(lambda: reservation_services.reject_reservation(reservation=r, actor=request.user, reason=request.data.get("reason", "")))
        return Response(ReservationSerializer(result).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        r = self.get_object()
        result = _handle(lambda: reservation_services.cancel_reservation_brand(reservation=r, actor=request.user, reason=request.data.get("reason", "")))
        return Response(ReservationSerializer(result).data)

    @action(detail=False, methods=["post"], url_path="join-waitlist")
    def join_waitlist(self, request):
        campaign = Campaign.objects.filter(pk=request.data.get("campaign")).first()
        if not campaign:
            raise ValidationError("Campaign not found.")
        entry = _handle(lambda: reservation_services.join_waitlist(campaign=campaign, creator_profile=_creator_profile(request.user), actor=request.user))
        return Response(WaitlistSerializer(entry).data, status=status.HTTP_201_CREATED)


class ParticipantViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ParticipantSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["status", "campaign", "creator"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        if u.is_superuser or u.role in ("admin", "staff"):
            return Participant.objects.all()
        brands = accessible_brands(u)
        return Participant.objects.filter(Q(creator__user=u) | Q(campaign__brand__in=brands))


class DeliverableViewSet(viewsets.ModelViewSet):
    serializer_class = DeliverableSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["status", "campaign", "participant", "creator", "platform"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        if u.is_superuser or u.role in ("admin", "staff"):
            return Deliverable.objects.all()
        brands = accessible_brands(u)
        return Deliverable.objects.filter(Q(creator__user=u) | Q(campaign__brand__in=brands))

    def perform_create(self, serializer):
        participant = Participant.objects.filter(pk=serializer.validated_data.get("participant_id") or self.request.data.get("participant")).first()
        if not participant:
            raise ValidationError("Participant not found.")
        def run():
            return deliverable_services.create_deliverable(participant=participant, actor=self.request.user, title=serializer.validated_data.get("title", ""), deliverable_type=serializer.validated_data.get("deliverable_type", "video"), description=serializer.validated_data.get("description", ""), platform=serializer.validated_data.get("platform", ""), due_date=serializer.validated_data.get("due_date"), instructions=serializer.validated_data.get("instructions", ""))
        serializer.instance = _handle(run)


class SubmissionViewSet(viewsets.ModelViewSet):
    serializer_class = SubmissionSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["status", "campaign", "creator", "deliverable", "participant"]
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        if u.is_superuser or u.role in ("admin", "staff"):
            return Submission.objects.all()
        brands = accessible_brands(u)
        return Submission.objects.filter(Q(creator__user=u) | Q(campaign__brand__in=brands))

    def create(self, request, *a, **kw):
        participant = Participant.objects.filter(pk=request.data.get("participant")).first()
        deliverable = Deliverable.objects.filter(pk=request.data.get("deliverable")).first()
        if not participant or not deliverable:
            raise ValidationError("participant and deliverable are required.")
        def run():
            s = submission_services.create_submission(participant=participant, deliverable=deliverable, actor=request.user, url=request.data.get("url", ""), platform=request.data.get("platform", ""), caption=request.data.get("caption", ""), description=request.data.get("description", ""), file_reference=request.data.get("file_reference", ""))
            return Response(SubmissionSerializer(s).data, status=status.HTTP_201_CREATED)
        return _handle(run)

    @action(detail=True, methods=["post"])
    def review(self, request, pk=None):
        s = self.get_object()
        result = _handle(lambda: submission_services.review_submission(submission=s, actor=request.user, decision=request.data.get("decision", ""), reason=request.data.get("reason", ""), feedback=request.data.get("feedback", "")))
        return Response(SubmissionSerializer(result).data)


class MetricSnapshotViewSet(viewsets.ModelViewSet):
    serializer_class = MetricSnapshotSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["campaign", "participant", "creator", "platform", "source", "verification_status"]
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        if u.is_superuser or u.role in ("admin", "staff"):
            return MetricSnapshot.objects.all()
        brands = accessible_brands(u)
        return MetricSnapshot.objects.filter(Q(creator__user=u) | Q(campaign__brand__in=brands))

    def create(self, request, *a, **kw):
        participant = Participant.objects.filter(pk=request.data.get("participant")).first()
        if not participant:
            raise ValidationError("participant is required.")
        def run():
            snap = submission_services.record_metric_snapshot(participant=participant, actor=request.user, views=request.data.get("views", 0), likes=request.data.get("likes", 0), comments=request.data.get("comments", 0), shares=request.data.get("shares", 0), platform=request.data.get("platform", ""), external_content_reference=request.data.get("external_content_reference", ""), unavailable_reason=request.data.get("unavailable_reason", ""), submission=Submission.objects.filter(pk=request.data.get("submission")).first() if request.data.get("submission") else None)
            return Response(MetricSnapshotSerializer(snap).data, status=status.HTTP_201_CREATED)
        return _handle(run)


class ContentListingViewSet(viewsets.ModelViewSet):
    serializer_class = ContentListingSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["status", "category", "niche", "creator", "currency"]
    search_fields = ["title", "description", "caption"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        if self.action == "list":
            return ContentListing.objects.filter(status=ContentListing.Status.PUBLISHED, is_available=True)
        if u.is_superuser or u.role in ("admin", "staff"):
            return ContentListing.objects.all()
        return ContentListing.objects.filter(Q(creator__user=u) | Q(status=ContentListing.Status.PUBLISHED, is_available=True))

    def perform_create(self, serializer):
        serializer.instance = _handle(lambda: market_services.create_listing(creator_profile=_creator_profile(self.request.user), actor=self.request.user, **{k: v for k, v in serializer.validated_data.items()}))

    def perform_update(self, serializer):
        listing = self.get_object()
        _handle(lambda: market_services.update_listing(listing=listing, actor=self.request.user, **{k: v for k, v in serializer.validated_data.items()}))
        serializer.instance.refresh_from_db()

    @action(detail=True, methods=["post"], url_path="submit-for-review")
    def submit_for_review(self, request, pk=None):
        listing = self.get_object()
        result = _handle(lambda: market_services.submit_listing_for_review(listing=listing, actor=request.user))
        return Response(ContentListingSerializer(result).data)

    @action(detail=True, methods=["post"])
    def publish(self, request, pk=None):
        listing = self.get_object()
        result = _handle(lambda: market_services.publish_listing(listing=listing, actor=request.user))
        return Response(ContentListingSerializer(result).data)

    @action(detail=True, methods=["post"])
    def archive(self, request, pk=None):
        listing = self.get_object()
        result = _handle(lambda: market_services.archive_listing(listing=listing, actor=request.user))
        return Response(ContentListingSerializer(result).data)

    @action(detail=True, methods=["post"])
    def favorite(self, request, pk=None):
        listing = self.get_object()
        fav = _handle(lambda: market_services.toggle_favorite(listing=listing, actor=request.user))
        return Response({"favorited": fav})


class LicensingRequestViewSet(viewsets.ModelViewSet):
    serializer_class = LicensingRequestSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["status", "usage_type", "brand", "creator", "listing"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        if u.is_superuser or u.role in ("admin", "staff"):
            return LicensingRequest.objects.all()
        brands = accessible_brands(u)
        return LicensingRequest.objects.filter(Q(creator__user=u) | Q(brand__in=brands) | Q(requested_by=u))

    def create(self, request, *a, **kw):
        listing = ContentListing.objects.filter(pk=request.data.get("listing")).first()
        brand = _brand_from_request(request, request.data.get("brand"))
        if not listing:
            raise ValidationError("listing is required.")
        data = {k: v for k, v in request.data.items() if k not in ("listing", "brand", "creator")}
        def run():
            r = licensing_services.create_request(listing=listing, brand=brand, actor=request.user, **data)
            return Response(LicensingRequestSerializer(r).data, status=status.HTTP_201_CREATED)
        return _handle(run)

    @action(detail=True, methods=["post"])
    def offer(self, request, pk=None):
        req = self.get_object()
        def run():
            o = licensing_services.make_offer(request_obj=req, actor=request.user, proposed_price=request.data.get("proposed_price"), currency=request.data.get("currency"), terms=request.data.get("terms") or {}, message=request.data.get("message", ""))
            return Response(LicensingOfferSerializer(o).data, status=status.HTTP_201_CREATED)
        return _handle(run)

    @action(detail=True, methods=["post"])
    def accept(self, request, pk=None):
        req = self.get_object()
        agreement = _handle(lambda: licensing_services.accept_request(request_obj=req, actor=request.user))
        return Response(LicensingAgreementSerializer(agreement).data)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        req = self.get_object()
        result = _handle(lambda: licensing_services.reject_request(request_obj=req, actor=request.user, reason=request.data.get("reason", "")))
        return Response(LicensingRequestSerializer(result).data)


class _BrandScopedViewSet(viewsets.ModelViewSet):
    permission_classes = [IsActiveNotSuspended]

    def brand_qs(self, model):
        u = self.request.user
        if u.is_superuser or u.role == "admin":
            return model.objects.all()
        brands = accessible_brands(u)
        return model.objects.filter(brand__in=brands) | model.objects.filter(brand__user=u)

    def _resolve_brand(self):
        return _brand_from_request(self.request, self.request.data.get("brand"))


class LeadViewSet(_BrandScopedViewSet):
    serializer_class = LeadSerializer
    filterset_fields = ["status", "assigned_to", "is_client"]
    search_fields = ["company_name", "industry", "notes"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        return self.brand_qs(Lead)

    def perform_create(self, serializer):
        brand = self._resolve_brand()
        serializer.instance = _handle(lambda: crm_services.create_lead(brand=brand, actor=self.request.user, lead_data={k: v for k, v in serializer.validated_data.items() if k != "brand"}))

    @action(detail=True, methods=["post"], url_path="change-stage")
    def change_stage(self, request, pk=None):
        lead = self.get_object()
        result = _handle(lambda: crm_services.change_stage(lead=lead, actor=request.user, new_status=request.data.get("status", "")))
        return Response(LeadSerializer(result).data)

    @action(detail=True, methods=["post"])
    def activity(self, request, pk=None):
        lead = self.get_object()
        a = _handle(lambda: crm_services.add_activity(lead=lead, actor=request.user, description=request.data.get("description", ""), activity_type=request.data.get("activity_type", "note")))
        return Response(LeadActivitySerializer(a).data, status=status.HTTP_201_CREATED)


class ContactViewSet(_BrandScopedViewSet):
    serializer_class = ContactSerializer
    filterset_fields = ["lead"]
    search_fields = ["name", "email", "phone"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        return self.brand_qs(Contact)

    def perform_create(self, serializer):
        serializer.save(brand=self._resolve_brand())


class LeadActivityViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = LeadActivitySerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["lead", "activity_type"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        brands = accessible_brands(u)
        return LeadActivity.objects.filter(brand__in=brands) | LeadActivity.objects.filter(brand__user=u)


class ProposalViewSet(_BrandScopedViewSet):
    serializer_class = ProposalSerializer
    filterset_fields = ["status", "brand", "lead"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        return self.brand_qs(Proposal)

    def create(self, request, *a, **kw):
        brand = self._resolve_brand()
        line_items = request.data.get("line_items") or []
        data = {k: v for k, v in request.data.items() if k not in ("line_items", "brand")}
        # multipart QueryDict values are lists - normalize single values
        def clean(d):
            out = {}
            for k, v in d.items():
                out[k] = v[0] if isinstance(v, list) and len(v) == 1 and not isinstance(v, (dict,)) else v
            return out
        def run():
            p = proposal_services.create_proposal(brand=brand, actor=request.user, proposal_data=clean(data), line_items=[clean(li) if isinstance(li, dict) else li for li in line_items])
            return Response(ProposalSerializer(p).data, status=status.HTTP_201_CREATED)
        return _handle(run)

    @action(detail=True, methods=["post"])
    def send(self, request, pk=None):
        p = self.get_object()
        result = _handle(lambda: proposal_services.send_proposal(proposal=p, actor=request.user))
        return Response(ProposalSerializer(result).data)

    @action(detail=True, methods=["post"])
    def accept(self, request, pk=None):
        p = self.get_object()
        campaign = _handle(lambda: proposal_services.accept_proposal(proposal=p, actor=request.user))
        return Response({"proposal": ProposalSerializer(p).data, "converted_campaign": CampaignSerializer(campaign).data, "published": False})

    @action(detail=True, methods=["post"])
    def decline(self, request, pk=None):
        p = self.get_object()
        result = _handle(lambda: proposal_services.decline_proposal(proposal=p, actor=request.user))
        return Response(ProposalSerializer(result).data)


class InvoiceViewSet(_BrandScopedViewSet):
    serializer_class = InvoiceSerializer
    filterset_fields = ["status", "brand", "currency"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        return self.brand_qs(Invoice)

    def create(self, request, *a, **kw):
        brand = self._resolve_brand()
        line_items = request.data.get("line_items") or []
        data = {k: v for k, v in request.data.items() if k not in ("line_items", "brand")}
        def clean(d):
            return {k: (v[0] if isinstance(v, list) and len(v) == 1 else v) for k, v in d.items()}
        def run():
            inv = invoice_services.create_invoice(brand=brand, actor=request.user, invoice_data=clean(data), line_items=[clean(li) for li in line_items])
            return Response(InvoiceSerializer(inv).data, status=status.HTTP_201_CREATED)
        return _handle(run)

    @action(detail=True, methods=["post"])
    def issue(self, request, pk=None):
        inv = self.get_object()
        result = _handle(lambda: invoice_services.issue_invoice(invoice=inv, actor=request.user))
        return Response(InvoiceSerializer(result).data)

    @action(detail=True, methods=["post"], url_path="manual-payment")
    def manual_payment(self, request, pk=None):
        inv = self.get_object()
        def run():
            rec = invoice_services.record_manual_payment(invoice=inv, actor=request.user, amount=request.data.get("amount"), currency=request.data.get("currency"), reference=request.data.get("reference", ""), note=request.data.get("note", ""))
            return Response({"manual_payment": ManualPaymentRecordSerializer(rec).data, "invoice": InvoiceSerializer(inv).data, "provider_confirmed": False}, status=status.HTTP_201_CREATED)
        return _handle(run)


class ConversationViewSet(viewsets.ModelViewSet):
    serializer_class = ConversationSerializer
    permission_classes = [IsActiveNotSuspended]
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        return Conversation.objects.filter(participants__user=self.request.user).distinct()

    def create(self, request, *a, **kw):
        user_ids = request.data.get("participant_ids") or []
        users = list(User.objects.filter(pk__in=user_ids))
        campaign = Campaign.objects.filter(pk=request.data.get("campaign")).first() if request.data.get("campaign") else None
        def run():
            conv = messaging_services.get_or_create_conversation(users=users, actor=request.user, subject=request.data.get("subject", ""), campaign=campaign)
            return Response(ConversationSerializer(conv).data, status=status.HTTP_201_CREATED)
        return _handle(run)

    @action(detail=True, methods=["post"])
    def send(self, request, pk=None):
        conv = self.get_object()
        def run():
            msg = messaging_services.send_message(conversation=conv, actor=request.user, body=request.data.get("body", ""), attachment_reference=request.data.get("attachment_reference", ""))
            return Response(MessageSerializer(msg).data, status=status.HTTP_201_CREATED)
        return _handle(run)

    @action(detail=True, methods=["post"], url_path="mark-read")
    def mark_read(self, request, pk=None):
        conv = self.get_object()
        _handle(lambda: messaging_services.mark_read(conversation=conv, user=request.user))
        return Response({"ok": True})

    @action(detail=True, methods=["get"])
    def messages(self, request, pk=None):
        conv = self.get_object()
        qs = conv.messages.order_by("created_at")
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(MessageSerializer(page, many=True).data)
        return Response(MessageSerializer(qs, many=True).data)


class NotificationViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = NotificationSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["notification_type", "is_read"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        return Notification.objects.filter(recipient=self.request.user)

    @action(detail=True, methods=["post"], url_path="mark-read")
    def mark_read(self, request, pk=None):
        n = self.get_object()
        from django.utils import timezone
        n.is_read = True
        n.read_at = timezone.now()
        n.save(update_fields=["is_read", "read_at"])
        return Response(NotificationSerializer(n).data)


class DisputeViewSet(viewsets.ModelViewSet):
    serializer_class = DisputeSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["status", "category"]
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        if u.is_superuser or u.role in ("admin", "staff"):
            return Dispute.objects.all()
        return Dispute.objects.filter(Q(opened_by=u) | Q(respondent=u))

    @action(detail=True, methods=["post"])
    def resolve(self, request, pk=None):
        d = self.get_object()
        result = _handle(lambda: dispute_services.resolve_dispute(dispute=d, actor=request.user, decision=request.data.get("decision", ""), decision_reason=request.data.get("decision_reason", "")))
        return Response(DisputeSerializer(result).data)



# --- Part 3: verification, fraud, reputation, analytics ---
from apps.verification.models import ContentVerification, SocialVerificationRequest
from apps.verification import services as verification_services
from apps.fraud_detection.models import FraudAssessment
from apps.fraud_detection import services as fraud_services
from apps.reputation.models import ReputationProfile
from apps.reputation.services import recompute_reputation
from apps.analytics.models import PerformanceSnapshot
from apps.analytics import services as analytics_services


class SocialVerificationRequestViewSet(viewsets.ModelViewSet):
    serializer_class = SocialVerificationRequestSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["status", "creator", "social_account"]
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        if u.is_superuser or getattr(u, "role", "") in ("admin", "staff"):
            return SocialVerificationRequest.objects.all()
        return SocialVerificationRequest.objects.filter(creator__user=u)

    def create(self, request, *a, **kw):
        account = SocialAccount.objects.filter(pk=request.data.get("social_account")).first()
        if not account:
            raise ValidationError("social_account is required.")
        def run():
            req, code = verification_services.request_social_verification(social_account=account, actor=request.user, evidence_url=request.data.get("evidence_url", ""), evidence_note=request.data.get("evidence_note", ""))
            data = SocialVerificationRequestSerializer(req).data
            data["verification_code"] = code
            return Response(data, status=status.HTTP_201_CREATED)
        return _handle(run)

    @action(detail=True, methods=["post"])
    def review(self, request, pk=None):
        req = self.get_object()
        result = _handle(lambda: verification_services.review_social_verification(request_obj=req, actor=request.user, decision=request.data.get("decision", ""), reason=request.data.get("reason", "")))
        return Response(SocialVerificationRequestSerializer(result).data)


class ContentVerificationViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ContentVerificationSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["status", "campaign", "creator", "ai_status"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        if u.is_superuser or getattr(u, "role", "") in ("admin", "staff"):
            return ContentVerification.objects.all()
        brands = accessible_brands(u)
        return ContentVerification.objects.filter(Q(creator__user=u) | Q(campaign__brand__in=brands))

    @action(detail=False, methods=["post"])
    def run(self, request):
        submission = Submission.objects.filter(pk=request.data.get("submission")).first()
        if not submission:
            raise ValidationError("submission is required.")
        def _run():
            # Creator (own), brand reviewer, or staff may trigger checks
            if submission.creator.user_id == request.user.pk or request.user.is_superuser or getattr(request.user, "role", "") in ("admin", "staff"):
                pass
            elif has_brand_permission(request.user, submission.campaign.brand, "review"):
                pass
            else:
                raise PermissionDenied("You cannot run verification checks for this submission.")
            v = verification_services.run_content_checks(submission=submission, actor=request.user)
            return Response(ContentVerificationSerializer(v).data)
        return _handle(_run)


class FraudAssessmentViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = FraudAssessmentSerializer
    permission_classes = [IsStaffOrAdmin]
    filterset_fields = ["status", "level", "subject_type", "campaign", "creator"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        return FraudAssessment.objects.all()

    @action(detail=True, methods=["post"])
    def review(self, request, pk=None):
        a = self.get_object()
        result = _handle(lambda: fraud_services.review_assessment(assessment=a, actor=request.user, status_name=request.data.get("status", ""), note=request.data.get("note", "")))
        return Response(FraudAssessmentSerializer(result).data)


class ReputationProfileViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ReputationProfileSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["creator"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        if u.is_superuser or getattr(u, "role", "") in ("admin", "staff"):
            return ReputationProfile.objects.all()
        return ReputationProfile.objects.filter(Q(creator__user=u) | Q(creator__is_public=True))

    @action(detail=False, methods=["post"])
    def recompute(self, request):
        creator = CreatorProfile.objects.filter(pk=request.data.get("creator")).first()
        if not creator:
            raise ValidationError("creator is required.")
        if creator.user_id != request.user.pk and not (request.user.is_superuser or getattr(request.user, "role", "") in ("admin", "staff")):
            raise PermissionDenied("You can recompute only your own reputation.")
        profile = recompute_reputation(creator)
        return Response(ReputationProfileSerializer(profile).data)


class PerformanceSnapshotViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = PerformanceSnapshotSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["campaign", "creator", "snapshot_date"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        if u.is_superuser or getattr(u, "role", "") in ("admin", "staff"):
            return PerformanceSnapshot.objects.all()
        brands = accessible_brands(u)
        return PerformanceSnapshot.objects.filter(Q(creator__user=u) | Q(campaign__brand__in=brands))


class CampaignAnalyticsViewSet(viewsets.ViewSet):
    serializer_class = CampaignAnalyticsSerializer
    permission_classes = [IsActiveNotSuspended]

    def list(self, request):
        u = request.user
        if u.is_superuser or getattr(u, "role", "") in ("admin", "staff"):
            camps = Campaign.objects.all()[:50]
        else:
            brands = accessible_brands(u)
            camps = Campaign.objects.filter(Q(brand__in=brands) | Q(participants__creator__user=u)).distinct()[:50]
        return Response([analytics_services.campaign_performance(c) for c in camps])

    def retrieve(self, request, pk=None):
        campaign = Campaign.objects.filter(pk=pk).first()
        if not campaign:
            raise ValidationError("Campaign not found.")
        u = request.user
        allowed = u.is_superuser or getattr(u, "role", "") in ("admin", "staff") or campaign.participants.filter(creator__user=u).exists() or campaign.brand_id in accessible_brands(u).values_list("pk", flat=True)
        if not allowed:
            raise PermissionDenied("No access to this campaign analytics.")
        return Response(analytics_services.campaign_performance(campaign))


class CreatorAnalyticsViewSet(viewsets.ViewSet):
    serializer_class = CreatorAnalyticsSerializer
    permission_classes = [IsActiveNotSuspended]

    def list(self, request):
        u = request.user
        if u.is_superuser or getattr(u, "role", "") in ("admin", "staff"):
            creators = CreatorProfile.objects.all()[:50]
        elif getattr(u, "role", "") == "creator":
            creators = CreatorProfile.objects.filter(user=u)
        else:
            creators = CreatorProfile.objects.none()
        return Response([analytics_services.creator_performance(c) for c in creators])

    def retrieve(self, request, pk=None):
        creator = CreatorProfile.objects.filter(pk=pk).first()
        if not creator:
            raise ValidationError("Creator not found.")
        u = request.user
        if creator.user_id != u.pk and not (u.is_superuser or getattr(u, "role", "") in ("admin", "staff")) and not creator.is_public:
            raise PermissionDenied("No access to this creator analytics.")
        return Response(analytics_services.creator_performance(creator))


# --- Part 4: payments, finance, wallet, partnerships, advanced fraud ---
from apps.payments.models import PaymentTransaction, Payout
from apps.payments import services as payment_services
from apps.finance.models import LedgerAccount, LedgerEntry
from apps.finance import services as finance_services
from apps.wallet.models import Wallet, WalletTransaction
from apps.wallet import services as wallet_services
from apps.partnerships.models import Partnership, Document, DocumentSignature
from apps.partnerships import services as partnership_services
from apps.fraud_detection import services as fraud_services


class PaymentTransactionViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = PaymentTransactionSerializer
    permission_classes = [IsStaffOrAdmin]
    filterset_fields = ["status", "invoice", "licensing_request"]
    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        return PaymentTransaction.objects.all()


class PayoutViewSet(viewsets.ModelViewSet):
    serializer_class = PayoutSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["status", "creator", "campaign", "currency"]
    http_method_names = ["get", "post", "head", "options"]
    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        if u.is_superuser or getattr(u, "role", "") in ("admin", "staff"):
            return Payout.objects.all()
        return Payout.objects.filter(creator__user=u)
    def create(self, request, *a, **kw):
        creator = CreatorProfile.objects.filter(user=request.user).first()
        if not creator:
            raise ValidationError("Creator profile required.")
        def _run():
            p = payment_services.request_payout(creator=creator, actor=request.user, amount=request.data.get("amount"), currency=request.data.get("currency", "NGN"), metadata=request.data.get("metadata") or {})
            return Response(PayoutSerializer(p).data, status=status.HTTP_201_CREATED)
        return _handle(_run)
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        p = self.get_object()
        result = _handle(lambda: payment_services.approve_payout(payout=p, actor=request.user))
        return Response(PayoutSerializer(result).data)
    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        p = self.get_object()
        result = _handle(lambda: payment_services.pay_payout(payout=p, actor=request.user, provider_reference=request.data.get("provider_reference", ""), provider_response=request.data.get("provider_response") or {}))
        return Response(PayoutSerializer(result).data)


class LedgerEntryViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = LedgerEntrySerializer
    permission_classes = [IsStaffOrAdmin]
    filterset_fields = ["account", "entry_group", "is_debit"]
    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        return LedgerEntry.objects.all()


class WalletViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = WalletSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["creator", "currency"]
    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        if u.is_superuser or getattr(u, "role", "") in ("admin", "staff"):
            return Wallet.objects.all()
        return Wallet.objects.filter(creator__user=u)


class WalletTransactionViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = WalletTransactionSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["wallet", "payout", "type"]
    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        if u.is_superuser or getattr(u, "role", "") in ("admin", "staff"):
            return WalletTransaction.objects.all()
        return WalletTransaction.objects.filter(wallet__creator__user=u)


class PartnershipViewSet(viewsets.ModelViewSet):
    serializer_class = PartnershipSerializer
    permission_classes = [IsActiveNotSuspended]
    filterset_fields = ["status", "brand", "creator", "campaign"]
    http_method_names = ["get", "post", "head", "options"]
    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        u = self.request.user
        if u.is_superuser or getattr(u, "role", "") in ("admin", "staff"):
            return Partnership.objects.all()
        return Partnership.objects.filter(Q(brand__user=u) | Q(creator__user=u))
    def perform_create(self, serializer):
        brand = _brand_from_request(self.request, serializer.validated_data.get("brand_id") or self.request.data.get("brand"))
        creator = CreatorProfile.objects.filter(pk=serializer.validated_data.get("creator_id") or self.request.data.get("creator")).first()
        if not creator:
            raise ValidationError("creator is required.")
        serializer.instance = _handle(lambda: partnership_services.create_partnership(brand=brand, actor=self.request.user, title=serializer.validated_data.get("title", ""), creator=creator, campaign=serializer.validated_data.get("campaign"), scope=serializer.validated_data.get("scope", ""), platforms=serializer.validated_data.get("platforms") or [], territory=serializer.validated_data.get("territory", ""), duration_days=int(serializer.validated_data.get("duration_days") or 30), fee=Decimal(str(serializer.validated_data.get("fee") or "0")), currency=(serializer.validated_data.get("currency") or "NGN").upper()))


class DocumentViewSet(viewsets.ModelViewSet):
    serializer_class = DocumentSerializer
    permission_classes = [IsStaffOrAdmin]
    filterset_fields = ["status"]
    http_method_names = ["get", "post", "head", "options"]
    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        return Document.objects.all()
    @action(detail=True, methods=["post"], url_path="request-signature")
    def request_signature(self, request, pk=None):
        doc = self.get_object()
        result = _handle(lambda: partnership_services.request_signature(document=doc, actor=request.user))
        return Response(DocumentSerializer(result).data)
    @action(detail=True, methods=["post"], url_path="record-signature")
    def record_signature(self, request, pk=None):
        doc = self.get_object()
        result = _handle(lambda: partnership_services.record_signature(document=doc, actor=request.user, provider_reference=request.data.get("provider_reference", ""), signature_method=request.data.get("signature_method", "provider_verified")))
        return Response(DocumentSerializer(result).data)


class DocumentSignatureViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = DocumentSignatureSerializer
    permission_classes = [IsStaffOrAdmin]
    filterset_fields = ["document", "user"]
    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.get_serializer().Meta.model.objects.none()
        return DocumentSignature.objects.all()


class FraudPatternViewSet(viewsets.ViewSet):
    permission_classes = [IsStaffOrAdmin]
    def list(self, request):
        return Response({"note": "Use /api/v1/fraud-assessments/ for assessments; pattern aggregation is via creator risk."})
    @action(detail=False, methods=["get"], url_path="creator-risk/(?P<creator_id>[^/.]+)")
    def creator_risk(self, request, creator_id=None):
        creator = CreatorProfile.objects.filter(pk=creator_id).first()
        if not creator:
            raise ValidationError("Creator not found.")
        return Response(fraud_services.creator_risk_summary(creator))
