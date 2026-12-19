from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.brands.models import BrandMembership, BrandProfile
from apps.brands.services import ensure_owner_membership
from apps.campaigns.models import Campaign
from apps.campaigns import services as campaign_services
from apps.content_marketplace import services as market_services
from apps.content_marketplace.models import ContentListing
from apps.creators.models import CreatorProfile
from apps.crm import services as crm_services
from apps.crm.models import Lead
from apps.deliverables.models import Deliverable
from apps.invoices import services as invoice_services
from apps.invoices.models import Invoice
from apps.licensing import services as licensing_services
from apps.messaging import services as messaging_services
from apps.proposals import services as proposal_services
from apps.proposals.models import Proposal
from apps.reservations.models import Participant, Reservation
from apps.reservations import services as reservation_services
from apps.reservations.services import CapacityFull
from apps.submissions import services as submission_services
from apps.submissions.models import Submission

PASSWORD = "Complex-pass-456!"


def make_brand(email="brand@example.test", company="Brand Co"):
    user = User.objects.create_user(email=email, username=email.split("@")[0], password=PASSWORD, role=User.Role.BRAND)
    brand = BrandProfile.objects.create(user=user, company_name=company)
    ensure_owner_membership(brand, user)
    return user, brand


def make_creator(email="creator@example.test", name="Creator One"):
    user = User.objects.create_user(email=email, username=email.split("@")[0], password=PASSWORD, role=User.Role.CREATOR)
    profile = CreatorProfile.objects.create(user=user, display_name=name, is_public=True)
    return user, profile


def make_staff(email="staff@example.test"):
    u, _ = User.objects.get_or_create(email=email, defaults={"username": email.split("@")[0] + "staff", "role": User.Role.STAFF})
    if not u.username.endswith("staff"):
        pass
    return u


def make_campaign(brand_user, brand, *, capacity=2, reward=Decimal("100.00"), budget=Decimal("1000.00"), status=Campaign.Status.DRAFT, **over):
    data = dict(
        title="Test Campaign", brief="Brief", platforms=["tiktok"],
        required_deliverables=[{"title": "Short video", "type": "video", "platform": "tiktok"}],
        total_budget=budget, reward_per_creator=reward, max_capacity=capacity, currency="NGN",
        minimum_views=1000, minimum_likes=100,
        submission_deadline=timezone.now() + timedelta(days=30),
    )
    data.update(over)
    campaign = campaign_services.create_campaign(brand=brand, actor=brand_user, **data)
    if status != Campaign.Status.DRAFT:
        campaign.status = "pending_review"
        campaign.save(update_fields=["status"])
        staff = make_staff("pubstaff@example.test")
        campaign_services.publish_campaign(campaign=campaign, actor=staff)
        if status != Campaign.Status.PUBLISHED:
            campaign.status = status
            campaign.save(update_fields=["status"])
    return campaign


class CampaignTermsTests(TestCase):
    def setUp(self):
        self.brand_user, self.brand = make_brand()

    def test_publish_readiness_blocks_incomplete(self):
        c = campaign_services.create_campaign(brand=self.brand, actor=self.brand_user, title="Empty", max_capacity=5)
        self.assertTrue(campaign_services.publish_readiness(c))
        with self.assertRaises(ValidationError):
            campaign_services.submit_for_review(campaign=c, actor=self.brand_user)

    def test_terms_snapshot_preserved_after_material_change(self):
        _, creator = make_creator()
        staff = make_staff()
        c = make_campaign(self.brand_user, self.brand, status=Campaign.Status.PUBLISHED)
        r = reservation_services.reserve_campaign(campaign=c, creator_profile=creator, actor=creator.user)
        self.assertEqual(str(r.terms_snapshot["reward_per_creator"]), "100.00")
        campaign_services.update_campaign(campaign=c, actor=self.brand_user, reward_per_creator=Decimal("250.00"))
        c.refresh_from_db()
        r.refresh_from_db()
        self.assertEqual(c.terms_version_label, "v2")
        self.assertEqual(str(r.terms_snapshot["reward_per_creator"]), "100.00")
        participant = r.participant
        self.assertEqual(str(participant.terms_snapshot["reward_per_creator"]), "100.00")

    def test_brand_must_not_publish_own_campaign(self):
        c = make_campaign(self.brand_user, self.brand)
        campaign_services.submit_for_review(campaign=c, actor=self.brand_user)
        with self.assertRaises(PermissionDenied):
            campaign_services.publish_campaign(campaign=c, actor=self.brand_user)


class ReservationCapacityTests(TestCase):
    def setUp(self):
        self.brand_user, self.brand = make_brand()
        self.campaign = make_campaign(self.brand_user, self.brand, capacity=2, status=Campaign.Status.PUBLISHED)

    def test_capacity_cannot_be_exceeded_and_duplicate_is_idempotent(self):
        _, c1 = make_creator("c1@example.test")
        _, c2 = make_creator("c2@example.test")
        _, c3 = make_creator("c3@example.test")
        r1 = reservation_services.reserve_campaign(campaign=self.campaign, creator_profile=c1, actor=c1.user, idempotency_key="k1")
        again = reservation_services.reserve_campaign(campaign=self.campaign, creator_profile=c1, actor=c1.user, idempotency_key="k1")
        self.assertEqual(r1.pk, again.pk)
        reservation_services.reserve_campaign(campaign=self.campaign, creator_profile=c2, actor=c2.user)
        with self.assertRaises(CapacityFull):
            reservation_services.reserve_campaign(campaign=self.campaign, creator_profile=c3, actor=c3.user)
        self.assertEqual(reservation_services.capacity_info(self.campaign)["used"], 2)

    def test_expiry_releases_temporary_capacity(self):
        _, c1 = make_creator("e1@example.test")
        r = reservation_services.reserve_campaign(campaign=self.campaign, creator_profile=c1, actor=c1.user)
        r.expires_at = timezone.now() - timedelta(minutes=1)
        r.save(update_fields=["expires_at"])
        self.assertEqual(reservation_services.expire_reservations(), 1)
        r.refresh_from_db()
        self.assertEqual(r.status, Reservation.Status.EXPIRED)
        self.assertEqual(reservation_services.capacity_info(self.campaign)["available"], 2)
        _, c2 = make_creator("e2@example.test")
        reservation_services.reserve_campaign(campaign=self.campaign, creator_profile=c2, actor=c2.user)

    def test_rejection_releases_and_approved_occupies_permanently(self):
        _, c1 = make_creator("r1@example.test")
        r1 = reservation_services.reserve_campaign(campaign=self.campaign, creator_profile=c1, actor=c1.user)
        reservation_services.reject_reservation(reservation=r1, actor=self.brand_user, reason="Not a fit")
        self.assertEqual(reservation_services.capacity_info(self.campaign)["available"], 2)
        _, c2 = make_creator("r2@example.test")
        r2 = reservation_services.reserve_campaign(campaign=self.campaign, creator_profile=c2, actor=c2.user)
        reservation_services.approve_reservation(reservation=r2, actor=self.brand_user)
        with self.assertRaises(ValidationError):
            reservation_services.withdraw_reservation(reservation=r2, actor=c2.user)
        self.assertEqual(reservation_services.capacity_info(self.campaign)["approved"], 1)

    def test_suspended_creator_cannot_reserve(self):
        user, profile = make_creator("susp@example.test")
        from apps.accounts.services import suspend_user
        suspend_user(actor=make_staff("s2@example.test"), target=user, reason="test")
        with self.assertRaises(PermissionDenied):
            reservation_services.reserve_campaign(campaign=self.campaign, creator_profile=profile, actor=user)


class ConcurrentReservationTests(TransactionTestCase):
    def setUp(self):
        self.brand_user, self.brand = make_brand("conc-brand@example.test", "Conc Brand")
        self.campaign = make_campaign(self.brand_user, self.brand, capacity=1, status=Campaign.Status.PUBLISHED, title="Conc Campaign")

    def test_concurrent_attempts_cannot_exceed_capacity(self):
        creators = [make_creator(f"conc{i}@example.test")[1] for i in range(4)]
        if connection.vendor == "postgresql":
            import threading
            results = []
            def attempt(profile):
                from django.db import connection as conn
                try:
                    reservation_services.reserve_campaign(campaign=self.campaign, creator_profile=profile, actor=profile.user)
                    results.append("ok")
                except Exception:
                    results.append("blocked")
                finally:
                    conn.close()
            threads = [threading.Thread(target=attempt, args=(p,)) for p in creators]
            [t.start() for t in threads]
            [t.join() for t in threads]
            self.assertEqual(results.count("ok"), 1)
        else:
            # SQLite in-memory test DB cannot share connections across threads;
            # sequential attempts still prove the transactional capacity guard.
            ok = 0
            for p in creators:
                try:
                    reservation_services.reserve_campaign(campaign=self.campaign, creator_profile=p, actor=p.user)
                    ok += 1
                except Exception:
                    pass
            self.assertEqual(ok, 1)
        self.assertLessEqual(Reservation.objects.filter(campaign=self.campaign, status__in=list(Reservation.OCCUPYING)).count(), 1)


class SubmissionReviewTests(TestCase):
    def setUp(self):
        self.brand_user, self.brand = make_brand()
        self.campaign = make_campaign(self.brand_user, self.brand, status=Campaign.Status.PUBLISHED)
        self.creator_user, self.creator = make_creator()
        self.reservation = reservation_services.reserve_campaign(campaign=self.campaign, creator_profile=self.creator, actor=self.creator_user)
        reservation_services.approve_reservation(reservation=self.reservation, actor=self.brand_user)
        self.deliverable = Deliverable.objects.filter(participant__creator=self.creator).first()

    def test_creator_submits_only_own_work(self):
        other_user, _ = make_creator("other@example.test")
        with self.assertRaises(PermissionDenied):
            submission_services.create_submission(participant=self.deliverable.participant, deliverable=self.deliverable, actor=other_user, url="https://example.test/x")

    def test_other_brand_cannot_review(self):
        sub = submission_services.create_submission(participant=self.deliverable.participant, deliverable=self.deliverable, actor=self.creator_user, url="https://example.test/post")
        other_brand_user, _ = make_brand("otherbrand@example.test", "Other Brand")
        with self.assertRaises(PermissionDenied):
            submission_services.review_submission(submission=sub, actor=other_brand_user, decision="approved")

    def test_rejection_requires_reason_and_history_preserved(self):
        sub = submission_services.create_submission(participant=self.deliverable.participant, deliverable=self.deliverable, actor=self.creator_user, url="https://example.test/post")
        with self.assertRaises(ValidationError):
            submission_services.review_submission(submission=sub, actor=self.brand_user, decision="rejected")
        submission_services.review_submission(submission=sub, actor=self.brand_user, decision="revision_requested", feedback="Fix caption")
        submission_services.review_submission(submission=sub, actor=self.brand_user, decision="approved", feedback="Good")
        sub.refresh_from_db()
        self.assertEqual(len(sub.review_history), 2)
        self.assertEqual(sub.status, Submission.Status.APPROVED)
        self.assertEqual(sub.reviews.count(), 2)

    def test_content_approval_separate_from_performance_qualification(self):
        sub = submission_services.create_submission(participant=self.deliverable.participant, deliverable=self.deliverable, actor=self.creator_user, url="https://example.test/post")
        submission_services.review_submission(submission=sub, actor=self.brand_user, decision="approved")
        participant = self.deliverable.participant
        self.assertFalse(submission_services.qualification_status(participant)["qualified"])
        submission_services.record_metric_snapshot(participant=participant, actor=self.creator_user, views=5000, likes=10)
        # views met, likes not met -> still not qualified
        self.assertFalse(submission_services.qualification_status(participant)["qualified"])
        submission_services.record_metric_snapshot(participant=participant, actor=self.creator_user, views=5000, likes=500)
        self.assertTrue(submission_services.qualification_status(participant)["qualified"])


class MarketplaceLicensingTests(TestCase):
    def setUp(self):
        self.brand_user, self.brand = make_brand()
        self.creator_user, self.creator = make_creator()

    def test_listing_ownership_and_publish_checks(self):
        listing = market_services.create_listing(creator_profile=self.creator, actor=self.creator_user, title="Video A", asking_price=Decimal("50"), currency="NGN", published_url="https://example.test/v")
        with self.assertRaises(ValidationError):
            market_services.submit_listing_for_review(listing=listing, actor=self.creator_user)
        listing.rights_declaration = "I hold rights to license this."
        listing.save()
        market_services.submit_listing_for_review(listing=listing, actor=self.creator_user)
        with self.assertRaises(PermissionDenied):
            market_services.publish_listing(listing=listing, actor=self.creator_user)
        market_services.publish_listing(listing=listing, actor=make_staff())
        self.assertEqual(listing.status, ContentListing.Status.PUBLISHED)

    def test_licensing_offer_accept_snapshot_and_payment_not_confirmed(self):
        listing = market_services.create_listing(creator_profile=self.creator, actor=self.creator_user, title="Video B", asking_price=Decimal("80"), currency="NGN", published_url="https://example.test/v2", rights_declaration="I hold rights.")
        market_services.submit_listing_for_review(listing=listing, actor=self.creator_user)
        market_services.publish_listing(listing=listing, actor=make_staff())
        req = licensing_services.create_request(listing=listing, brand=self.brand, actor=self.brand_user, usage_type="paid_advertising", proposed_price=Decimal("60"), currency="NGN", duration_days=30, territory="NG")
        licensing_services.make_offer(request_obj=req, actor=self.creator_user, proposed_price=Decimal("75"))
        agreement = licensing_services.accept_request(request_obj=req, actor=self.brand_user)
        self.assertEqual(str(agreement.snapshot["price"]), "75")
        self.assertFalse(req.payment_confirmed)
        self.assertFalse(agreement.is_ip_transfer)
        self.assertGreaterEqual(len(req.negotiation_history), 3)


class CrmProposalInvoiceTests(TestCase):
    def setUp(self):
        self.brand_user, self.brand = make_brand()
        self.other_user, self.other_brand = make_brand("b2@example.test", "Brand Two")

    def test_crm_isolation_and_won_conversion(self):
        lead = crm_services.create_lead(brand=self.brand, actor=self.brand_user, lead_data={"company_name": "Acme", "estimated_value": Decimal("100")})
        crm_services.change_stage(lead=lead, actor=self.brand_user, new_status="won")
        lead.refresh_from_db()
        self.assertTrue(lead.is_client)
        self.assertEqual(Lead.objects.filter(company_name="Acme").count(), 1)
        with self.assertRaises(PermissionDenied):
            crm_services.change_stage(lead=lead, actor=self.other_user, new_status="lost")

    def test_proposal_accept_creates_draft_only_and_expiry(self):
        p = proposal_services.create_proposal(brand=self.brand, actor=self.brand_user, proposal_data={"title": "Q1 Program", "creator_quantity": 2, "currency": "NGN", "valid_until": timezone.now() - timedelta(days=1)}, line_items=[{"description": "Program", "quantity": Decimal("2"), "unit_price": Decimal("100")}])
        proposal_services.send_proposal(proposal=p, actor=self.brand_user)
        campaign = proposal_services.accept_proposal(proposal=p, actor=self.brand_user)
        self.assertEqual(campaign.status, Campaign.Status.DRAFT)
        p2 = proposal_services.create_proposal(brand=self.brand, actor=self.brand_user, proposal_data={"title": "Old", "valid_until": timezone.now() - timedelta(hours=1)})
        proposal_services.send_proposal(proposal=p2, actor=self.brand_user)
        self.assertEqual(proposal_services.expire_proposals() >= 1, True)
        p2.refresh_from_db()
        self.assertEqual(p2.status, Proposal.Status.EXPIRED)

    def test_invoice_decimal_currency_and_manual_payment(self):
        inv = invoice_services.create_invoice(brand=self.brand, actor=self.brand_user, invoice_data={"client_name": "Acme", "currency": "NGN", "tax_rate": Decimal("10")}, line_items=[{"description": "Svc", "quantity": Decimal("2"), "unit_price": Decimal("50.00")}])
        self.assertEqual(inv.total, Decimal("110.00"))
        with self.assertRaises(ValidationError):
            invoice_services.create_invoice(brand=self.brand, actor=self.brand_user, invoice_data={"currency": "NGN"}, line_items=[{"description": "X", "quantity": Decimal("1"), "unit_price": Decimal("1"), "currency": "USD"}])
        invoice_services.issue_invoice(invoice=inv, actor=self.brand_user)
        rec = invoice_services.record_manual_payment(invoice=inv, actor=self.brand_user, amount=Decimal("60"), reference="bank-ref")
        self.assertFalse(rec.is_provider_confirmed)
        self.assertEqual(rec.recorded_by, self.brand_user)
        inv.refresh_from_db()
        self.assertEqual(inv.outstanding_balance, Decimal("50.00"))
        self.assertEqual(inv.status, Invoice.Status.PARTIALLY_PAID)
        # reminder idempotency
        r1, created1 = invoice_services.send_invoice_reminder(invoice=inv, reminder_type="due", period_key="2026-01")
        r2, created2 = invoice_services.send_invoice_reminder(invoice=inv, reminder_type="due", period_key="2026-01")
        self.assertTrue(created1)
        self.assertFalse(created2)
        self.assertEqual(r1.pk, r2.pk)

    def test_overdue_update(self):
        inv = invoice_services.create_invoice(brand=self.brand, actor=self.brand_user, invoice_data={"currency": "NGN", "due_date": timezone.localdate() - timedelta(days=2)}, line_items=[{"description": "Svc", "quantity": Decimal("1"), "unit_price": Decimal("10")}])
        invoice_services.issue_invoice(invoice=inv, actor=self.brand_user)
        invoice_services.update_overdue_invoices()
        inv.refresh_from_db()
        self.assertEqual(inv.status, Invoice.Status.OVERDUE)


class MessagingNotificationTests(TestCase):
    def test_only_participants_can_send(self):
        u1, _ = make_creator("m1@example.test")
        u2, _ = make_creator("m2@example.test")
        u3, _ = make_creator("m3@example.test")
        conv = messaging_services.get_or_create_conversation(users=[u2], actor=u1, subject="Hi")
        messaging_services.send_message(conversation=conv, actor=u1, body="Hello")
        with self.assertRaises(PermissionDenied):
            messaging_services.send_message(conversation=conv, actor=u3, body="Intruder")
        self.assertEqual(messaging_services.unread_count(u2, conv), 1)
        messaging_services.mark_read(conversation=conv, user=u2)
        self.assertEqual(messaging_services.unread_count(u2, conv), 0)

    def test_notification_isolation_via_api(self):
        from rest_framework.test import APIClient
        u1, _ = make_creator("n1@example.test")
        u2, _ = make_creator("n2@example.test")
        from apps.notifications.services import notify
        notify(recipient=u1, title="For u1", notification_type="system", send_email=False)
        client = APIClient()
        client.force_authenticate(u2)
        resp = client.get("/api/v1/notifications/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["count"], 0)


class ApiPermissionTests(TestCase):
    def setUp(self):
        from rest_framework.test import APIClient
        self.client = APIClient()
        self.brand_user, self.brand = make_brand()
        self.creator_user, self.creator = make_creator()

    def test_creator_cannot_create_campaign_via_api(self):
        self.client.force_authenticate(self.creator_user)
        resp = self.client.post("/api/v1/campaigns/", {"title": "X", "brand": str(self.brand.pk)}, format="json")
        self.assertIn(resp.status_code, (400, 403))

    def test_brand_isolation_campaign_not_visible_to_other_brand_as_draft(self):
        from apps.campaigns import services as cs
        c = cs.create_campaign(brand=self.brand, actor=self.brand_user, title="Secret Draft")
        other_user, _ = make_brand("iso@example.test", "Iso Brand")
        self.client.force_authenticate(other_user)
        resp = self.client.get("/api/v1/campaigns/")
        ids = [str(x["id"]) for x in resp.data["results"]]
        self.assertNotIn(str(c.pk), ids)

    def test_suspended_user_api_blocked(self):
        from apps.accounts.services import suspend_user
        suspend_user(actor=make_staff("suspstaff@example.test"), target=self.creator_user)
        self.client.force_authenticate(self.creator_user)
        resp = self.client.get("/api/v1/creator-profiles/")
        self.assertEqual(resp.status_code, 403)

    def test_canonical_reservation_via_api_and_capacity(self):
        campaign = make_campaign(self.brand_user, self.brand, capacity=1, status=Campaign.Status.PUBLISHED, title="API Camp")
        self.client.force_authenticate(self.creator_user)
        resp = self.client.post("/api/v1/reservations/", {"campaign": str(campaign.pk), "idempotency_key": "api-1"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp2 = self.client.post("/api/v1/reservations/", {"campaign": str(campaign.pk), "idempotency_key": "api-1"}, format="json")
        self.assertEqual(resp2.data["id"], resp.data["id"])
