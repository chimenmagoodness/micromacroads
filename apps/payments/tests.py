from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.brands.models import BrandProfile
from apps.brands.services import ensure_owner_membership
from apps.campaigns import services as campaign_services
from apps.campaigns.models import Campaign
from apps.creators.models import CreatorProfile
from apps.finance import services as finance_services
from apps.finance.models import LedgerAccount, LedgerEntry
from apps.invoices import services as invoice_services
from apps.invoices.models import Invoice
from apps.licensing import services as licensing_services
from apps.submissions import services as submission_services
from apps.payments import services as payment_services
from apps.payments.models import PaymentTransaction, Payout
from apps.payments.services_provider import verify_webhook, provider_status
from apps.partnerships import services as partnership_services
from apps.partnerships.models import Document, DocumentSignature, Partnership
from apps.fraud_detection import services as fraud_services
from apps.reservations import services as reservation_services
from apps.wallet import services as wallet_services
from apps.wallet.models import Wallet, WalletTransaction

PASSWORD = "Complex-pass-456!"


def make_brand(email="p4brand@example.test"):
    user = User.objects.create_user(email=email, username=email.split("@")[0], password=PASSWORD, role=User.Role.BRAND)
    brand = BrandProfile.objects.create(user=user, company_name="P4 Brand")
    ensure_owner_membership(brand, user)
    return user, brand


def make_creator(email="p4creator@example.test"):
    user = User.objects.create_user(email=email, username=email.split("@")[0], password=PASSWORD, role=User.Role.CREATOR)
    return user, CreatorProfile.objects.create(user=user, display_name="P4 Creator", is_public=True)


def make_staff(email="p4staff@example.test"):
    u, _ = User.objects.get_or_create(email=email, defaults={"username": "p4staffx", "role": User.Role.STAFF})
    return u


def published_campaign(brand_user, brand, **over):
    data = dict(title="P4 Camp", brief="Brief", platforms=["tiktok"], required_deliverables=[{"title": "Video", "type": "video", "platform": "tiktok"}], total_budget=Decimal("1000"), reward_per_creator=Decimal("100"), max_capacity=5, currency="NGN", minimum_views=1000, minimum_likes=100, submission_deadline=timezone.now() + timezone.timedelta(days=30))
    data.update(over)
    c = campaign_services.create_campaign(brand=brand, actor=brand_user, **data)
    campaign_services.submit_for_review(campaign=c, actor=brand_user)
    campaign_services.publish_campaign(campaign=c, actor=make_staff())
    return c


def setup_invoice():
    brand_user, brand = make_brand()
    creator_user, creator = make_creator()
    campaign = published_campaign(brand_user, brand)
    reservation_services.reserve_campaign(campaign=campaign, creator_profile=creator, actor=creator_user)
    reservation_services.approve_reservation(reservation=campaign.reservations.first(), actor=brand_user)
    deliverable = creator.deliverables.first()
    sub = submission_services.create_submission(participant=deliverable.participant, deliverable=deliverable, actor=creator_user, url="https://www.tiktok.com/@x/p4v", platform="tiktok", caption="Hi #ad")
    submission_services.review_submission(submission=sub, actor=brand_user, decision="approved")
    inv = invoice_services.create_invoice(brand=brand, actor=brand_user, invoice_data={"client_name": "Acme", "currency": "NGN", "due_date": timezone.localdate()}, line_items=[{"description": "Campaign", "quantity": Decimal("1"), "unit_price": Decimal("100")}])
    invoice_services.issue_invoice(invoice=inv, actor=brand_user)
    return brand_user, brand, creator_user, creator, campaign, inv


class PaymentTransactionTests(TestCase):
    def test_provider_status_and_unconfigured_initialize(self):
        self.assertEqual(provider_status()["provider"], "paystack")
        from apps.payments.services_provider import PaymentNotConfigured
        with self.assertRaises(PaymentNotConfigured):
            payment_services.initialize_transaction(email="a@example.test", amount=Decimal("10"))

    def test_webhook_hmac(self):
        body = b'{"event":"charge.success"}'
        secret = "sk_test_p4"
        import hmac, hashlib
        sig = hmac.new(secret.encode(), body, hashlib.sha512).hexdigest()
        self.assertTrue(verify_webhook(raw_body=body, signature=sig, secret=secret))
        self.assertFalse(verify_webhook(raw_body=b"{}", signature=sig, secret=secret))


class InvoicePaymentWebhookTests(TestCase):
    def test_confirmed_webhook_marks_invoice_paid_and_provider_confirmed(self):
        brand_user, brand, creator_user, creator, campaign, inv = setup_invoice()
        self.assertEqual(inv.status, Invoice.Status.ISSUED)
        tx = payment_services.initiate_invoice_payment(invoice=inv, actor=brand_user, reference="REF-P4-1")
        self.assertEqual(tx.status, PaymentTransaction.Status.INITIATED)
        payment_services.confirm_payment_webhook(tx=tx, provider_reference="ch_p4_1", provider_response={"status": "success"})
        tx.refresh_from_db()
        inv.refresh_from_db()
        self.assertEqual(tx.status, PaymentTransaction.Status.SUCCESS)
        self.assertEqual(inv.status, Invoice.Status.PAID)
        rec = inv.manual_payments.first()
        self.assertIsNotNone(rec)
        self.assertTrue(rec.is_provider_confirmed)
        self.assertEqual(rec.recorded_by, None)  # system/webhook
        # Idempotent: re-confirming is a no-op
        payment_services.confirm_payment_webhook(tx=tx, provider_reference="ch_p4_1", provider_response={"status": "success"})
        self.assertEqual(inv.manual_payments.count(), 1)

    def test_licensing_payment_confirmed_via_webhook(self):
        brand_user, brand = make_brand()
        creator_user, creator = make_creator()
        from apps.content_marketplace import services as market_services
        listing = market_services.create_listing(creator_profile=creator, actor=creator_user, title="P4 Lic", asking_price=Decimal("80"), currency="NGN", published_url="https://example.test/v", rights_declaration="I hold rights.")
        market_services.submit_listing_for_review(listing=listing, actor=creator_user)
        market_services.publish_listing(listing=listing, actor=make_staff())
        req = licensing_services.create_request(listing=listing, brand=brand, actor=brand_user, usage_type="paid_advertising", proposed_price=Decimal("60"), currency="NGN", duration_days=30, territory="NG")
        licensing_services.make_offer(request_obj=req, actor=creator_user, proposed_price=Decimal("70"))
        licensing_services.accept_request(request_obj=req, actor=brand_user)
        tx = PaymentTransaction.objects.create(licensing_request=req, reference="LIC-REF-P4", amount=Decimal("70"), currency="NGN", status=PaymentTransaction.Status.INITIATED)
        payment_services.confirm_payment_webhook(tx=tx, provider_reference="ch_lic", provider_response={"status": "success"})
        req.refresh_from_db()
        self.assertTrue(req.payment_confirmed)


class LedgerAndEscrowTests(TestCase):
    def test_double_entry_balanced(self):
        finance_services._ensure_account("EXP_CAMPAIGN_SPEND", "Campaign Spend", "expense")
        finance_services._ensure_account("REV_PLATFORM", "Platform Revenue", "revenue")
        d, c = finance_services.record_balanced_entry(entry_group="g1", debit_account="EXP_CAMPAIGN_SPEND", credit_account="REV_PLATFORM", amount=Decimal("100"), description="campaign spend")
        self.assertTrue(d.is_debit and not c.is_debit)
        self.assertEqual(d.amount, c.amount)
        self.assertEqual(d.entry_group, c.entry_group)

        dr = sum(e.amount for e in LedgerEntry.objects.filter(entry_group="g1", is_debit=True))
        cr = sum(e.amount for e in LedgerEntry.objects.filter(entry_group="g1", is_debit=False))
        self.assertEqual(dr, cr)

    def test_escrow_hold_and_release(self):
        brand_user, brand = make_brand()
        creator_user, creator = make_creator()
        campaign = published_campaign(brand_user, brand)
        finance_services._ensure_account("ASSET_ESCROW_HELD", "Escrow Held", "asset")
        finance_services._ensure_account("LIAB_ESCROW", "Escrow Liability", "liability")
        finance_services._ensure_account("REV_CREATOR_PAYOUT", "Creator Payout", "revenue")
        d, c = finance_services.escrow_hold(campaign=campaign, amount=Decimal("500"), actor=brand_user)
        dr = sum(e.amount for e in LedgerEntry.objects.filter(entry_group__startswith=f"escrow:{campaign.pk}", is_debit=True))
        cr = sum(e.amount for e in LedgerEntry.objects.filter(entry_group__startswith=f"escrow:{campaign.pk}", is_debit=False))
        self.assertEqual(dr, cr)
        d2, c2 = finance_services.escrow_release_to_creator(campaign=campaign, creator=creator, amount=Decimal("500"), actor=make_staff())
        self.assertTrue(d2.is_debit and not c2.is_debit)


class WalletAndPayoutTests(TestCase):
    def test_payout_flow_debits_wallet_only_when_approved_and_paid(self):
        brand_user, brand = make_brand()
        creator_user, creator = make_creator()
        wallet, _ = Wallet.objects.get_or_create(creator=creator)
        wallet_services.credit_wallet(creator=creator, amount=Decimal("1000"), description="escrow release", actor=make_staff())
        wallet.refresh_from_db()
        self.assertEqual(wallet.balance, Decimal("1000"))
        payout = payment_services.request_payout(creator=creator, actor=creator_user, amount=Decimal("400"), currency="NGN")
        self.assertEqual(payout.status, Payout.Status.REQUESTED)
        # approval alone does not debit wallet
        wallet.refresh_from_db()
        self.assertEqual(wallet.balance, Decimal("1000"))
        payment_services.approve_payout(payout=payout, actor=make_staff())
        wallet.refresh_from_db()
        self.assertEqual(wallet.balance, Decimal("1000"))
        payment_services.pay_payout(payout=payout, actor=make_staff(), provider_reference="tr_p4", provider_response={"ok": True})
        payout.refresh_from_db()
        wallet.refresh_from_db()
        self.assertEqual(payout.status, Payout.Status.PAID)
        self.assertEqual(wallet.balance, Decimal("600"))
        self.assertEqual(WalletTransaction.objects.filter(wallet=wallet, type=WalletTransaction.Type.DEBIT).count(), 1)

    def test_insufficient_balance_rejected(self):
        _, creator = make_creator()
        with self.assertRaises(ValidationError):
            payment_services.request_payout(creator=creator, actor=creator.user, amount=Decimal("100"), currency="NGN")


class DocumentSignatureTests(TestCase):
    def test_signature_boundary_not_faked(self):
        brand_user, brand = make_brand()
        creator_user, creator = make_creator()
        doc = partnership_services.create_document(brand=brand, actor=brand_user, title="Ambassador Agreement", parties=[str(brand.pk), str(creator.pk)])
        self.assertEqual(doc.status, Document.Status.DRAFT)
        partnership_services.request_signature(document=doc, actor=make_staff())
        doc.refresh_from_db()
        self.assertEqual(doc.status, Document.Status.PENDING_SIGNATURE)
        # Not signed until a provider reference is recorded
        sig = partnership_services.record_signature(document=doc, actor=brand_user, provider_reference="sig_p4_1")
        doc.refresh_from_db()
        self.assertEqual(doc.status, Document.Status.SIGNED)
        self.assertTrue(DocumentSignature.objects.filter(document=doc, user=brand_user).exists())

    def test_non_staff_cannot_request_signature(self):
        brand_user, brand = make_brand()
        doc = partnership_services.create_document(brand=brand, actor=brand_user, title="T", parties=[])
        with self.assertRaises(PermissionDenied):
            partnership_services.request_signature(document=doc, actor=brand_user)

    def test_partnership_created(self):
        brand_user, brand = make_brand()
        creator_user, creator = make_creator()
        p = partnership_services.create_partnership(brand=brand, actor=brand_user, title="Ambassador", creator=creator, fee=Decimal("500"))
        self.assertEqual(p.status, Partnership.Status.DRAFT)


class FraudPatternTests(TestCase):
    def test_creator_risk_summary(self):
        _, creator = make_creator()
        summary = fraud_services.creator_risk_summary(creator)
        self.assertEqual(summary["creator_id"], str(creator.pk))
        self.assertIn("aggregated_level", summary)
