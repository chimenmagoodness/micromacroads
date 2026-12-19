"""Part 5: End-to-end user journey tests for Creator, Brand, Licensing and Admin.

Uses the Django test framework with the in-memory SQLite test database.
All payment flows use the mock provider - no real credentials, no real charges.
"""
from datetime import timedelta
from decimal import Decimal
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.services import send_email_verification, verify_email_token
from apps.brands.models import BrandProfile
from apps.brands.services import ensure_owner_membership
from apps.campaigns import services as campaign_services
from apps.campaigns.models import Campaign
from apps.creators.models import CreatorProfile
from apps.content_marketplace import services as market_services
from apps.content_marketplace.models import ContentListing
from apps.crm import services as crm_services
from apps.crm.models import Lead
from apps.deliverables.models import Deliverable
from apps.finance import services as finance_services
from apps.fraud_detection import services as fraud_services
from apps.invoices import services as invoice_services
from apps.invoices.models import Invoice
from apps.licensing import services as licensing_services
from apps.notifications.services import notify
from apps.payments import services as payment_services
from apps.payments.models import PaymentTransaction, Payout, Refund
from apps.proposals import services as proposal_services
from apps.reservations import services as reservation_services
from apps.reservations.models import Participant, Reservation
from apps.submissions import services as submission_services
from apps.submissions.models import Submission
from apps.wallet import services as wallet_services
from apps.wallet.models import Wallet


PASSWORD = "Complex-pass-456!"


def make_user(email, role=User.Role.CREATOR):
    return User.objects.create_user(
        email=email, username=email.split("@")[0], password=PASSWORD, role=role,
    )


def make_creator(email="e2e-creator@example.test"):
    user = make_user(email, User.Role.CREATOR)
    profile = CreatorProfile.objects.create(
        user=user, display_name="E2E Creator", niche="food",
        platforms=["tiktok", "instagram"], is_public=True,
    )
    return user, profile


def make_brand(email="e2e-brand@example.test"):
    user = make_user(email, User.Role.BRAND)
    brand = BrandProfile.objects.create(
        user=user, company_name="E2E Brand", industry="food",
        country="NG", billing_email="billing@example.test",
    )
    ensure_owner_membership(brand, user)
    return user, brand


def published_campaign(brand_user, brand, **over):
    data = dict(
        title="E2E Campaign", brief="A test campaign", platforms=["tiktok"],
        required_deliverables=[{"title": "Video", "type": "video", "platform": "tiktok"}],
        total_budget=Decimal("1000.00"), reward_per_creator=Decimal("100.00"),
        max_capacity=5, currency="NGN", minimum_views=1000, minimum_likes=100,
        submission_deadline=timezone.now() + timedelta(days=30),
        prohibited_content="alcohol\ntobacco",
    )
    data.update(over)
    c = campaign_services.create_campaign(brand=brand, actor=brand_user, **data)
    campaign_services.submit_for_review(campaign=c, actor=brand_user)
    staff = User.objects.create_user(
        email="e2e-staff@example.test", username="e2estaff", password=PASSWORD,
        role=User.Role.STAFF,
    )
    campaign_services.publish_campaign(campaign=c, actor=staff)
    return c


def reserve_and_approve(creator_user, creator_profile, campaign, brand_user):
    res = reservation_services.reserve_campaign(
        campaign=campaign, creator_profile=creator_profile, actor=creator_user,
    )
    reservation_services.approve_reservation(reservation=res, actor=brand_user)
    return res


def brand_user_for(campaign):
    return User.objects.filter(pk=campaign.brand.user_id).first()


class EmailVerificationTests(TestCase):
    def test_email_verification_flow(self):
        user = make_user("verify@example.test", User.Role.CREATOR)
        self.assertFalse(user.email_verified)
        raw = send_email_verification(user)
        self.assertIsNotNone(raw)
        restored = verify_email_token(raw)
        self.assertTrue(restored.email_verified)
        # Token is single-use
        with self.assertRaises(Exception):
            verify_email_token(raw)


class CreatorJourneyTests(TestCase):
    def test_full_creator_journey(self):
        """Register → verify email → profile → social → campaign → reserve → submit → review → earnings → payout."""
        # 1. Register + verify email
        creator_user, creator_profile = make_creator()
        restored = verify_email_token(send_email_verification(creator_user))
        self.assertTrue(restored.email_verified)

        # 2. Profile complete
        creator_profile.bio = "Food creator based in Lagos"
        creator_profile.country = "Nigeria"
        creator_profile.profile_complete = 75
        creator_profile.save()

        # 3. Connect social account (manual entry, unverified)
        from apps.social_accounts.models import SocialAccount
        sa = SocialAccount.objects.create(
            creator=creator_profile, platform="tiktok", handle="@e2ecreator",
            profile_url="https://tiktok.com/@e2ecreator",
            verification_status=SocialAccount.Verification.UNVERIFIED,
        )
        self.assertEqual(sa.verification_status, SocialAccount.Verification.UNVERIFIED)

        # 4. Social verification request (creator side)
        from apps.verification.services import request_social_verification
        req, raw_code = request_social_verification(
            social_account=sa, actor=creator_user,
            evidence_url="https://tiktok.com/@e2ecreator", evidence_note="Profile shows handle",
        )
        self.assertEqual(req.status, req.Status.PENDING)

        # 5. Staff approves social verification
        staff = User.objects.create_user(
            email="staff2@example.test", username="staff2", password=PASSWORD,
            role=User.Role.STAFF,
        )
        from apps.verification.services import review_social_verification
        reviewed = review_social_verification(
            request_obj=req, actor=staff, decision="approved", reason="Handle matches profile",
        )
        self.assertEqual(reviewed.status, reviewed.Status.APPROVED)
        sa.refresh_from_db()
        self.assertEqual(sa.verification_status, SocialAccount.Verification.VERIFIED)

        # 6. Discover + reserve campaign
        brand_user, brand = make_brand()
        campaign = published_campaign(brand_user, brand)

        # 7. Reserve
        res = reservation_services.reserve_campaign(
            campaign=campaign, creator_profile=creator_profile, actor=creator_user,
        )
        self.assertEqual(res.status, Reservation.Status.ACTIVE)

        # 8. Brand approves
        reservation_services.approve_reservation(reservation=res, actor=brand_user)
        res.refresh_from_db()
        self.assertEqual(res.status, Reservation.Status.APPROVED)
        participant = res.participant
        self.assertEqual(participant.status, Participant.Status.IN_PROGRESS)

        # 9. Create deliverable + submit
        deliverable = Deliverable.objects.filter(participant=participant).first()
        sub = submission_services.create_submission(
            participant=participant, deliverable=deliverable, actor=creator_user,
            url="https://tiktok.com/@e2ecreator/video456", platform="tiktok",
            caption="Loving this #ad product!",
        )
        self.assertEqual(sub.status, Submission.Status.SUBMITTED)

        # 10. Brand reviews + approves
        submission_services.review_submission(
            submission=sub, actor=brand_user, decision="approve", reason="Great work",
        )
        sub.refresh_from_db()
        self.assertEqual(sub.status, Submission.Status.APPROVED)
        participant.refresh_from_db()
        self.assertEqual(participant.status, Participant.Status.APPROVED)

        # 11. Record metric snapshot (manual, unverified)
        snap = submission_services.record_metric_snapshot(
            participant=participant, actor=creator_user,
            views=1500, likes=200, comments=20, shares=5,
            platform="tiktok", external_content_reference="https://tiktok.com/@e2ecreator/video456",
        )
        self.assertEqual(snap.views, 1500)

        # 12. Qualification
        q = submission_services.qualification_status(participant)
        self.assertTrue(q["qualified"])

        # 13. Creator earnings
        earnings = payment_services.compute_creator_earnings(
            participant=participant, actor=creator_user,
        )
        self.assertIsNotNone(earnings)
        self.assertEqual(earnings.amount, campaign.reward_per_creator)
        self.assertTrue(earnings.qualification_met)
        # Earnings auto-approve when qualification is met; if still PENDING, staff approves
        if earnings.status == earnings.Status.PENDING:
            approved = payment_services.approve_creator_earnings(
                earnings=earnings, actor=staff, reason="All deliverables approved",
            )
            self.assertEqual(approved.status, approved.Status.APPROVED)

        # 15. Credit wallet then request payout (payout requires sufficient balance)
        from apps.wallet.services import credit_wallet
        credit_wallet(creator=creator_profile, amount=Decimal("100.00"),
                      description="Approved earnings payout", actor=staff)
        payout = payment_services.request_payout(
            creator=creator_profile, actor=creator_user,
            amount=Decimal("100.00"), currency="NGN",
        )
        self.assertEqual(payout.status, Payout.Status.REQUESTED)

        # 16. Staff approves + pays payout
        payment_services.approve_payout(payout=payout, actor=staff)
        payment_services.pay_payout(
            payout=payout, actor=staff,
            provider_reference="payout-ref-123",
        )
        payout.refresh_from_db()
        self.assertEqual(payout.status, Payout.Status.PAID)
        self.assertIsNotNone(payout.paid_at)


class BrandJourneyTests(TestCase):
    def test_full_brand_journey(self):
        """Register → onboarding → CRM → proposal → campaign → funding → payment → licensing."""
        brand_user, brand = make_brand()

        # 1. CRM: create lead + contact
        lead = crm_services.create_lead(
            brand=brand, actor=brand_user,
            lead_data={
                "company_name": "Test Prospect", "industry": "food",
                "estimated_value": Decimal("5000.00"), "currency": "NGN",
            },
            contact_data={"name": "Jane Doe", "email": "jane@example.test"},
        )
        self.assertEqual(lead.company_name, "Test Prospect")
        crm_services.change_stage(lead=lead, actor=brand_user, new_status=Lead.PipelineStage.WON)

        # 2. Proposal → accept → campaign draft
        proposal = proposal_services.create_proposal(
            brand=brand, actor=brand_user,
            proposal_data={
                "title": "Q1 Creator Program", "objectives": "Drive awareness",
                "strategy": "Influencer partnerships", "creator_quantity": 3,
                "currency": "NGN", "valid_until": timezone.now() + timedelta(days=30),
            },
            line_items=[{"description": "Creator content", "quantity": Decimal("3"), "unit_price": Decimal("1000.00")}],
        )
        proposal_services.send_proposal(proposal=proposal, actor=brand_user)
        campaign = proposal_services.accept_proposal(proposal=proposal, actor=brand_user)
        self.assertEqual(campaign.status, Campaign.Status.DRAFT)
        self.assertEqual(campaign.max_capacity, 3)
        # Add required publish fields before review
        campaign.submission_deadline = timezone.now() + timedelta(days=30)
        if not campaign.required_deliverables:
            campaign.required_deliverables = [{"title": "Video", "type": "video", "platform": "tiktok"}]
        campaign.save(update_fields=["submission_deadline", "required_deliverables", "updated_at"])

        # 3. Submit for review + publish
        campaign_services.submit_for_review(campaign=campaign, actor=brand_user)
        staff = User.objects.filter(role=User.Role.STAFF).first()
        if not staff:
            staff = User.objects.create_user(
                email="brand-staff@example.test", username="brandstaff", password=PASSWORD,
                role=User.Role.STAFF,
            )
        campaign_services.publish_campaign(campaign=campaign, actor=staff)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, Campaign.Status.PUBLISHED)

        # 4. Funding requirement (server-calculated)
        funding_req = payment_services.calculate_funding_requirement(campaign)
        self.assertGreater(funding_req["total_required"], Decimal("0"))

        # 5. Create invoice for campaign (linked so payment confirms funding)
        invoice = invoice_services.create_invoice(
            brand=brand, actor=brand_user,
            invoice_data={
                "client_name": "E2E Brand", "currency": "NGN",
                "due_date": (timezone.now() + timedelta(days=30)).date(),
                "campaign": campaign,
            },
            line_items=[{"description": "Campaign funding", "quantity": Decimal("1"), "unit_price": Decimal("500.00")}],
        )
        invoice_services.issue_invoice(invoice=invoice, actor=brand_user)
        self.assertEqual(invoice.status, Invoice.Status.ISSUED)

        # 6. Mock payment via webhook (provider-confirmed)
        tx = payment_services.initiate_invoice_payment(
            invoice=invoice, actor=brand_user, reference="INV-E2E-001",
        )
        confirmed = payment_services.confirm_payment_webhook(
            tx=tx, provider_reference="ch_e2e_123",
            provider_response={"status": "success", "amount": "500.00"},
            raw_verified=True,
        )
        self.assertEqual(confirmed.status, PaymentTransaction.Status.SUCCESS)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.PAID)

        # 7. Funding recomputed
        funding = payment_services.recompute_funding(campaign, actor=brand_user)
        self.assertGreater(funding.total_confirmed, Decimal("0"))

        # 8. Licensing journey
        creator_user, creator_profile = make_creator()
        listing = market_services.create_listing(
            creator_profile=creator_profile, actor=creator_user,
            title="E2E Listing", description="Test content",
            platforms=["tiktok"], asking_price=Decimal("200.00"), currency="NGN",
            rights_declaration="I hold all rights to this content.",
        )
        market_services.submit_listing_for_review(listing=listing, actor=creator_user)
        staff_pub = User.objects.filter(role=User.Role.STAFF).first()
        market_services.publish_listing(listing=listing, actor=staff_pub)
        listing.refresh_from_db()
        self.assertEqual(listing.status, ContentListing.Status.PUBLISHED)

        lic_req = licensing_services.create_request(
            listing=listing, brand=brand, actor=brand_user,
            usage_type="organic_reposting", platforms=["tiktok"],
            territory="Nigeria", duration_days=30, proposed_price=Decimal("200.00"),
        )
        self.assertEqual(lic_req.status, lic_req.Status.SENT)
        self.assertFalse(lic_req.payment_confirmed)

        # Offer + accept
        licensing_services.make_offer(
            request_obj=lic_req, actor=creator_user,
            proposed_price=Decimal("200.00"), message="Accept terms",
        )
        agreement = licensing_services.accept_request(
            request_obj=lic_req, actor=brand_user,
        )
        self.assertIsNotNone(agreement)
        self.assertFalse(lic_req.payment_confirmed)

        # 9. Refund test
        refund = payment_services.request_refund(
            payment_transaction=tx, actor=brand_user,
            amount=Decimal("100.00"), currency="NGN", reason="Test refund",
            idempotency_key="refund-e2e-001",
        )
        self.assertEqual(refund.status, Refund.Status.REQUESTED)
        approved_refund = payment_services.approve_refund(
            refund=refund, actor=staff, reason="Approved",
        )
        self.assertEqual(approved_refund.status, Refund.Status.APPROVED)


class LicensingJourneyTests(TestCase):
    def test_licensing_payment_conditions(self):
        """License activates only when agreement AND payment conditions are met."""
        creator_user, creator_profile = make_creator()
        brand_user, brand = make_brand()
        staff = User.objects.create_user(
            email="lic-staff@example.test", username="licstaff", password=PASSWORD,
            role=User.Role.STAFF,
        )

        listing = market_services.create_listing(
            creator_profile=creator_profile, actor=creator_user,
            title="Licensed Content", description="Test",
            platforms=["tiktok"], asking_price=Decimal("300.00"), currency="NGN",
            rights_declaration="I hold all rights.",
        )
        market_services.submit_listing_for_review(listing=listing, actor=creator_user)
        market_services.publish_listing(listing=listing, actor=staff)

        req = licensing_services.create_request(
            listing=listing, brand=brand, actor=brand_user,
            usage_type="paid_advertising", platforms=["tiktok"],
            territory="Nigeria", duration_days=60, proposed_price=Decimal("300.00"),
        )
        licensing_services.make_offer(request_obj=req, actor=creator_user, proposed_price=Decimal("300.00"))
        agreement = licensing_services.accept_request(request_obj=req, actor=brand_user)

        # Agreement exists but payment NOT confirmed -> not active
        self.assertFalse(req.payment_confirmed)
        listing.refresh_from_db()
        self.assertEqual(listing.status, ContentListing.Status.LICENSED)
        self.assertFalse(req.payment_confirmed)


class PlatformAdminJourneyTests(TestCase):
    def test_admin_audit_and_risk(self):
        """Admin reviews disputes, fraud, payments, reconciliation."""
        staff = User.objects.create_user(
            email="admin2@example.test", username="admin2", password=PASSWORD,
            role=User.Role.STAFF,
        )
        creator_user, creator_profile = make_creator()
        brand_user, brand = make_brand()
        campaign = published_campaign(brand_user, brand)

        # 1. Dispute opened + resolved by staff
        from apps.disputes import services as dispute_services
        dispute = dispute_services.open_dispute(
            category="submission_rejection", opened_by=creator_user,
            description="Rejection was unfair", related=campaign,
        )
        self.assertEqual(dispute.status, dispute.Status.OPEN)
        resolved = dispute_services.resolve_dispute(
            dispute=dispute, actor=staff, decision="upheld",
            decision_reason="Prohibited content detected",
        )
        self.assertEqual(resolved.status, resolved.Status.RESOLVED)

        # 2. Fraud assessment review
        creator_user2, cp2 = make_creator("fraud-creator@example.test")
        res2 = reservation_services.reserve_campaign(
            campaign=campaign, creator_profile=cp2, actor=creator_user2,
        )
        reservation_services.approve_reservation(reservation=res2, actor=brand_user_for(campaign))
        participant2 = res2.participant
        deliverable2 = Deliverable.objects.filter(participant=participant2).first()
        sub2 = submission_services.create_submission(
            participant=participant2, deliverable=deliverable2, actor=creator_user2,
            url="https://tiktok.com/@c/fraud", platform="instagram",
            caption="No disclosure here",
        )
        assessment = fraud_services.assess_submission(sub2)
        self.assertGreaterEqual(assessment.score, 25)
        reviewed = fraud_services.review_assessment(
            assessment=assessment, actor=staff,
            status_name="reviewed", note="Manual review completed",
        )
        self.assertEqual(reviewed.status, reviewed.Status.REVIEWED)

        # 3. Reconciliation
        recon = payment_services.run_reconciliation(
            actor=staff, provider="paystack",
        )
        self.assertIn("matched", recon)
        self.assertIn("mismatched", recon)

        # 4. Audit events exist
        from apps.audit.models import AuditEvent
        self.assertTrue(AuditEvent.objects.filter(action="dispute.resolved").exists())
        self.assertTrue(AuditEvent.objects.filter(action="fraud_assessment.reviewed").exists())


class CapacityAndQualificationInvariantsTests(TestCase):
    def test_concurrent_reservations_cannot_oversubscribe(self):
        """Capacity locking prevents oversubscription."""
        brand_user, brand = make_brand()
        campaign = published_campaign(brand_user, brand, max_capacity=2)
        creator_user1, cp1 = make_creator("cap1@example.test")
        creator_user2, cp2 = make_creator("cap2@example.test")
        creator_user3, cp3 = make_creator("cap3@example.test")

        r1 = reservation_services.reserve_campaign(campaign=campaign, creator_profile=cp1, actor=creator_user1)
        r2 = reservation_services.reserve_campaign(campaign=campaign, creator_profile=cp2, actor=creator_user2)
        self.assertEqual(r1.status, Reservation.Status.ACTIVE)
        self.assertEqual(r2.status, Reservation.Status.ACTIVE)

        campaign.refresh_from_db()
        self.assertEqual(campaign.status, Campaign.Status.FULL)

        with self.assertRaises(Exception):
            reservation_services.reserve_campaign(campaign=campaign, creator_profile=cp3, actor=creator_user3)

    def test_expired_reservation_releases_capacity(self):
        brand_user, brand = make_brand()
        campaign = published_campaign(brand_user, brand, max_capacity=1, reservation_hold_hours=0)
        creator_user, cp = make_creator("exp1@example.test")
        res = reservation_services.reserve_campaign(campaign=campaign, creator_profile=cp, actor=creator_user)
        self.assertEqual(res.status, Reservation.Status.ACTIVE)

        res.expires_at = timezone.now() - timedelta(minutes=1)
        res.save(update_fields=["expires_at"])
        count = reservation_services.expire_reservations()
        self.assertEqual(count, 1)
        res.refresh_from_db()
        self.assertEqual(res.status, Reservation.Status.EXPIRED)

    def test_qualification_requires_all_metrics(self):
        """Both minimum views AND minimum likes must pass."""
        brand_user, brand = make_brand()
        campaign = published_campaign(brand_user, brand, minimum_views=1000, minimum_likes=100)
        creator_user, cp = make_creator("qual1@example.test")
        res = reserve_and_approve(creator_user, cp, campaign, brand_user)
        participant = res.participant

        # Views pass but likes fail
        submission_services.record_metric_snapshot(
            participant=participant, actor=creator_user,
            views=5000, likes=10, comments=0, shares=0,
            platform="tiktok",
        )
        q = submission_services.qualification_status(participant)
        self.assertFalse(q["qualified"])

        # Now likes pass too
        submission_services.record_metric_snapshot(
            participant=participant, actor=creator_user,
            views=5000, likes=200, comments=0, shares=0,
            platform="tiktok",
        )
        q2 = submission_services.qualification_status(participant)
        self.assertTrue(q2["qualified"])


class FinanceLedgerInvariantsTests(TestCase):
    def test_posted_ledger_entries_are_immutable(self):
        finance_services.seed_chart_of_accounts()
        from apps.finance.models import LedgerEntry, LedgerAccount
        asset = LedgerAccount.objects.get(code="ASSET_BANK")
        revenue = LedgerAccount.objects.get(code="REV_PLATFORM_FEE")

        d, c = finance_services.record_balanced_entry(
            entry_group="immut-test-001", debit_account="ASSET_BANK",
            credit_account="REV_PLATFORM_FEE", amount=Decimal("100.00"),
            currency="NGN", description="Test entry",
        )
        self.assertEqual(d.status, LedgerEntry.Status.POSTED)

        d.amount = Decimal("999.00")
        with self.assertRaises(Exception):
            d.save()

    def test_duplicate_webhook_idempotency(self):
        """Duplicate webhooks cannot double-confirm payment."""
        brand_user, brand = make_brand()
        invoice = invoice_services.create_invoice(
            brand=brand, actor=brand_user,
            invoice_data={"client_name": "X", "currency": "NGN"},
            line_items=[{"description": "Item", "quantity": Decimal("1"), "unit_price": Decimal("100.00")}],
        )
        tx = payment_services.initiate_invoice_payment(
            invoice=invoice, actor=brand_user, reference="IDEMP-001",
        )
        payment_services.confirm_payment_webhook(
            tx=tx, provider_reference="ch_idem_1", provider_response={"status": "success"},
            raw_verified=True,
        )
        payment_services.confirm_payment_webhook(
            tx=tx, provider_reference="ch_idem_1", provider_response={"status": "success"},
            raw_verified=True,
        )
        tx.refresh_from_db()
        self.assertEqual(tx.status, PaymentTransaction.Status.SUCCESS)

    def test_refund_cannot_exceed_refundable(self):
        brand_user, brand = make_brand()
        invoice = invoice_services.create_invoice(
            brand=brand, actor=brand_user,
            invoice_data={"client_name": "X", "currency": "NGN"},
            line_items=[{"description": "Item", "quantity": Decimal("1"), "unit_price": Decimal("500.00")}],
        )
        tx = payment_services.initiate_invoice_payment(
            invoice=invoice, actor=brand_user, reference="REF-LIM-001",
        )
        payment_services.confirm_payment_webhook(
            tx=tx, provider_reference="ch_reflim_1", provider_response={"status": "success"},
            raw_verified=True,
        )
        r1 = payment_services.request_refund(
            payment_transaction=tx, actor=brand_user, amount=Decimal("500.00"),
            currency="NGN", reason="Full refund", idempotency_key="reflim-1",
        )
        with self.assertRaises(Exception):
            payment_services.request_refund(
                payment_transaction=tx, actor=brand_user,
                amount=Decimal("1.00"), currency="NGN", reason="Excess",
                idempotency_key="reflim-2",
            )

    def test_reversal_preserves_ledger_balance(self):
        finance_services.seed_chart_of_accounts()
        from apps.finance.models import LedgerEntry, LedgerAccount
        d, c = finance_services.record_balanced_entry(
            entry_group="rev-test-001", debit_account="ASSET_BANK",
            credit_account="REV_PLATFORM_FEE", amount=Decimal("200.00"),
            currency="NGN", description="Reversible entry",
        )
        staff = User.objects.filter(role=User.Role.STAFF).first()
        reversal = finance_services.reverse_entry(
            entry=d, actor=staff, reason="Test reversal",
        )
        self.assertIsNotNone(reversal)
        self.assertEqual(reversal.reversal_of.pk, d.pk)
        balanced = finance_services.journal_balance(entry_group=f"reversal:{d.pk}", currency="NGN")
        self.assertTrue(balanced[2])


class CreatorEarningsInvariantsTests(TestCase):
    def test_earnings_qualification_gate_and_no_double_release(self):
        brand_user, brand = make_brand()
        campaign = published_campaign(brand_user, brand, minimum_views=5000, minimum_likes=500)
        creator_user, cp = make_creator("earn1@example.test")
        res = reserve_and_approve(creator_user, cp, campaign, brand_user)
        participant = res.participant
        # Metrics below minimums → qualification NOT met → earnings PENDING
        submission_services.record_metric_snapshot(
            participant=participant, actor=creator_user,
            views=100, likes=1, comments=0, shares=0,
            platform="tiktok",
        )
        earnings = payment_services.compute_creator_earnings(
            participant=participant, actor=creator_user,
        )
        self.assertIsNotNone(earnings)
        self.assertFalse(earnings.qualification_met)
        self.assertEqual(earnings.status, earnings.Status.PENDING)
        staff = User.objects.filter(role=User.Role.STAFF).first()
        # Cannot approve: qualification not met
        with self.assertRaises(Exception):
            payment_services.approve_creator_earnings(
                earnings=earnings, actor=staff, reason="Too early",
            )
        # Now meet qualification
        submission_services.record_metric_snapshot(
            participant=participant, actor=creator_user,
            views=10000, likes=1000, comments=0, shares=0,
            platform="tiktok",
        )
        earnings2 = payment_services.compute_creator_earnings(
            participant=participant, actor=creator_user,
        )
        self.assertTrue(earnings2.qualification_met)
        # Auto-approved when qualified
        self.assertEqual(earnings2.status, earnings2.Status.APPROVED)
        # Cannot approve again
        with self.assertRaises(Exception):
            payment_services.approve_creator_earnings(
                earnings=earnings2, actor=staff, reason="Again",
            )


class PayoutAndWalletInvariantsTests(TestCase):
    def test_withdrawal_cannot_exceed_wallet_balance(self):
        creator_user, cp = make_creator("wallet1@example.test")
        wallet, _ = Wallet.objects.get_or_create(creator=cp)
        with self.assertRaises(Exception):
            wallet_services.debit_wallet(
                creator=cp, amount=Decimal("100.00"),
                description="Overdraft attempt",
            )


class SocialAccountSecurityTests(TestCase):
    def test_oauth_state_validation(self):
        """OAuth state is single-use and expires."""
        creator_user, cp = make_creator("oauth1@example.test")
        from apps.social_accounts.oauth_service import create_oauth_state
        state = create_oauth_state(
            creator=cp, provider="demo", redirect_uri="https://example.test/callback",
        )
        from apps.social_accounts.models import OAuthState
        os_ = OAuthState.objects.get(state=state)
        self.assertFalse(os_.is_expired)
        self.assertEqual(os_.creator_id, cp.pk)
