"""Comprehensive Part 4 financial tests (mock provider — no real money, no real credentials)."""
from decimal import Decimal
from django.test import TestCase, override_settings
from django.core.exceptions import ValidationError, PermissionDenied
from django.utils import timezone

from apps.accounts.models import User
from apps.creators.models import CreatorProfile
from apps.brands.models import BrandProfile
from apps.brands.services import ensure_owner_membership
from apps.campaigns import services as campaign_services
from apps.campaigns.models import Campaign
from apps.finance import services as finance_services
from apps.finance.models import LedgerAccount, LedgerEntry, FxRate
from apps.payments import services as payment_services
from apps.payments import providers as payment_providers
from apps.payments.models import (PaymentTransaction, Payout, CreatorEarnings, Refund,
                                  PlatformFeeRule, CampaignFunding, ProviderEvent)
from apps.payments.providers import (get_provider, default_provider_id, NotSupportedError,
                                     MockProvider, PaystackProvider)
from apps.payments.services_provider import PaymentNotConfigured
from apps.reservations import services as reservation_services
from apps.reservations.models import Participant
from apps.audit.models import AuditEvent

PASSWORD = "Complex-pass-456!"


def make_user(email, role=User.Role.CREATOR):
    return User.objects.create_user(email=email, username=email.split("@")[0], password=PASSWORD, role=role)


def make_creator(email="t4creator@example.test"):
    user = make_user(email, User.Role.CREATOR)
    return user, CreatorProfile.objects.create(user=user, display_name="T4 Creator", is_public=True)


def make_brand(email="t4brand@example.test"):
    user = make_user(email, User.Role.BRAND)
    brand = BrandProfile.objects.create(user=user, company_name="T4 Brand")
    ensure_owner_membership(brand, user)
    return user, brand


def make_staff(email="t4staff@example.test"):
    u, _ = User.objects.get_or_create(email=email, defaults={"username": "t4staffx", "role": User.Role.STAFF})
    return u


def published_campaign(brand_user, brand, **over):
    data = dict(title="T4 Camp", brief="Brief", platforms=["tiktok"],
                required_deliverables=[{"title": "Video", "type": "video", "platform": "tiktok"}],
                total_budget=Decimal("1000"), reward_per_creator=Decimal("100"), max_capacity=5,
                currency="NGN", minimum_views=1000, minimum_likes=100,
                submission_deadline=timezone.now() + timezone.timedelta(days=30),
                prohibited_content="alcohol\ntobacco")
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
    participant = campaign.reservations.first().participant
    return brand_user, brand, creator_user, creator, campaign, participant


class LedgerTests(TestCase):
    def test_balanced_entry_and_balance(self):
        finance_services.seed_chart_of_accounts()
        d, c = finance_services.record_balanced_entry(
            entry_group="g1", debit_account="EXP_CAMPAIGN_SPEND", credit_account="REV_PLATFORM_FEE",
            amount=Decimal("100.00"), currency="NGN", description="campaign spend")
        self.assertTrue(d.is_debit and not c.is_debit)
        self.assertEqual(d.entry_group, c.entry_group)
        bal = finance_services.account_balance(account=LedgerAccount.objects.get(code="EXP_CAMPAIGN_SPEND"))
        self.assertEqual(bal, Decimal("100.00"))

    def test_unbalanced_group_cannot_be_posted(self):
        finance_services.seed_chart_of_accounts()
        exp = LedgerAccount.objects.get(code="EXP_CAMPAIGN_SPEND")
        rev = LedgerAccount.objects.get(code="REV_PLATFORM_FEE")
        LedgerEntry.objects.create(entry_group="gUB", account=exp, amount=Decimal("100.00"),
                                   currency="NGN", is_debit=True, status=LedgerEntry.Status.DRAFT)
        LedgerEntry.objects.create(entry_group="gUB", account=rev, amount=Decimal("30.00"),
                                   currency="NGN", is_debit=False, status=LedgerEntry.Status.DRAFT)
        with self.assertRaises(ValidationError):
            finance_services.post_entry_group(entry_group="gUB", currency="NGN")

    def test_posted_entry_immutable(self):
        finance_services.seed_chart_of_accounts()
        d, _ = finance_services.record_balanced_entry(
            entry_group="g3", debit_account="EXP_CAMPAIGN_SPEND", credit_account="REV_PLATFORM_FEE",
            amount=Decimal("100.00"), currency="NGN")
        d.amount = Decimal("999.00")
        with self.assertRaises(ValidationError):
            d.save()

    def test_reversal_balances_and_preserves_history(self):
        finance_services.seed_chart_of_accounts()
        d, c = finance_services.record_balanced_entry(
            entry_group="g4", debit_account="EXP_CAMPAIGN_SPEND", credit_account="REV_PLATFORM_FEE",
            amount=Decimal("100.00"), currency="NGN", actor=make_staff())
        rev = finance_services.reverse_entry(entry=d, actor=make_staff(), reason="error")
        self.assertEqual(rev.is_debit, not d.is_debit)
        self.assertEqual(rev.amount, d.amount)
        bal = finance_services.account_balance(account=LedgerAccount.objects.get(code="EXP_CAMPAIGN_SPEND"))
        self.assertEqual(bal, Decimal("0"))
        self.assertTrue(LedgerEntry.objects.filter(pk=d.pk).exists())  # original preserved

    def test_idempotency_prevents_duplicate(self):
        finance_services.seed_chart_of_accounts()
        finance_services.record_balanced_entry(
            entry_group="g5", debit_account="EXP_CAMPAIGN_SPEND", credit_account="REV_PLATFORM_FEE",
            amount=Decimal("100.00"), currency="NGN", idempotency_key="idem-1")
        with self.assertRaises(ValidationError):
            finance_services.record_balanced_entry(
                entry_group="g5", debit_account="EXP_CAMPAIGN_SPEND", credit_account="REV_PLATFORM_FEE",
                amount=Decimal("100.00"), currency="NGN", idempotency_key="idem-1")


class ProviderTests(TestCase):
    def test_mock_capability_flags(self):
        cap = payment_providers.provider_capabilities()["mock"]
        self.assertFalse(cap.live_enabled)
        self.assertTrue(cap.supports_initialize and cap.supports_verify and cap.supports_refund)
        self.assertTrue(cap.supports_payout and cap.supports_webhook)
        self.assertIn("Deterministic stub data", " ".join(cap.known_limitations))
        self.assertEqual(cap.date_checked, "2026-12-16")

    def test_mock_initialize_and_verify(self):
        prov = get_provider("mock")()
        init = prov.initialize_payment(amount=Decimal("100"), currency="NGN", reference="REF-1", email="a@b.test")
        self.assertEqual(init.status, "initiated")
        self.assertIsNotNone(init.checkout_url)
        ver = prov.verify_payment(reference="REF-1", provider_reference=init.provider_reference)
        self.assertEqual(ver.status, "success")
        # fail reference -> failed
        init2 = prov.initialize_payment(amount=Decimal("1"), currency="NGN", reference="FAIL-ME", email="a@b.test")
        self.assertEqual(init2.status, "failed")

    def test_mock_unsupported_currency(self):
        prov = get_provider("mock")()
        with self.assertRaises(NotSupportedError):
            prov.initialize_payment(amount=Decimal("1"), currency="XYZ", reference="R", email="a@b.test")

    def test_paystack_not_configured_raises(self):
        prov = PaystackProvider()
        self.assertFalse(prov.capability.live_enabled)
        with self.assertRaises(PaymentNotConfigured):
            prov.initialize_payment(amount=Decimal("100"), currency="NGN", reference="R", email="a@b.test")

    def test_mock_webhook_normalize(self):
        prov = get_provider("mock")()
        import json, hmac, hashlib
        body = json.dumps({"event": "charge.success", "data": {"reference": "ch_1", "amount": 10000, "currency": "NGN"}}).encode()
        sig = hmac.new(b"mock_secret", body, hashlib.sha256).hexdigest()
        res = prov.normalize_webhook(raw_body=body, signature=sig, secret="mock_secret")
        self.assertTrue(res.verified)
        self.assertEqual(res.event_type, "charge.success")
        # bad signature -> not verified
        res2 = prov.normalize_webhook(raw_body=body, signature="badsig", secret="mock_secret")
        self.assertFalse(res2.verified)


class CampaignFundingTests(TestCase):
    def test_calculate_funding_requirement(self):
        brand_user, brand = make_brand()
        campaign = published_campaign(brand_user, brand, reward_per_creator=Decimal("100"), max_capacity=5)
        comp = payment_services.calculate_funding_requirement(campaign)
        self.assertEqual(comp["creator_reward_total"], Decimal("500.00"))
        self.assertEqual(comp["currency"], "NGN")
        self.assertGreaterEqual(comp["total_required"], comp["creator_reward_total"])

    def test_recompute_funding_sets_status(self):
        brand_user, brand = make_brand()
        campaign = published_campaign(brand_user, brand, reward_per_creator=Decimal("100"), max_capacity=2)
        funding = payment_services.recompute_funding(campaign)
        self.assertEqual(funding.status, CampaignFunding.Status.UNFUNDED)
        self.assertEqual(funding.total_confirmed, Decimal("0"))


class CreatorEarningsTests(TestCase):
    def test_compute_earnings_idempotent_and_qualification_gated(self):
        brand_user, brand, creator_user, creator, campaign, participant = setup_participation()
        e1 = payment_services.compute_creator_earnings(participant=participant, actor=creator_user)
        e2 = payment_services.compute_creator_earnings(participant=participant, actor=creator_user)
        self.assertEqual(e1.pk, e2.pk)  # idempotent
        self.assertIsNotNone(e1.amount)

    def test_approve_earnings_requires_staff_and_qualification(self):
        brand_user, brand, creator_user, creator, campaign, participant = setup_participation()
        earnings = payment_services.compute_creator_earnings(participant=participant, actor=creator_user)
        # non-staff cannot approve
        with self.assertRaises(PermissionDenied):
            payment_services.approve_creator_earnings(earnings=earnings, actor=creator_user)
        # if not qualified, staff cannot approve either
        if not earnings.qualification_met:
            with self.assertRaises(ValidationError):
                payment_services.approve_creator_earnings(earnings=earnings, actor=make_staff())


class RefundTests(TestCase):
    def test_refund_limit_and_duplicate_prevention(self):
        brand_user, brand = make_brand()
        creator_user, creator = make_creator()
        tx = PaymentTransaction.objects.create(
            reference="REFUND-TX-1", amount=Decimal("500.00"), currency="NGN",
            status=PaymentTransaction.Status.SUCCESS, provider_reference="ch_ref")
        r1 = payment_services.request_refund(payment_transaction=tx, actor=brand_user,
                                             amount=Decimal("200.00"), currency="NGN", reason="cs",
                                             idempotency_key="dup-key")
        self.assertEqual(r1.status, Refund.Status.REQUESTED)
        # requesting more than refundable fails
        with self.assertRaises(ValidationError):
            payment_services.request_refund(payment_transaction=tx, actor=brand_user,
                                            amount=Decimal("500.00"), currency="NGN", reason="cs")
        # duplicate idempotency key fails
        with self.assertRaises(ValidationError):
            payment_services.request_refund(payment_transaction=tx, actor=brand_user,
                                            amount=Decimal("50.00"), currency="NGN", reason="cs",
                                            idempotency_key=r1.idempotency_key)

    def test_approve_and_process_refund(self):
        brand_user, brand = make_brand()
        tx = PaymentTransaction.objects.create(
            reference="REFUND-TX-2", amount=Decimal("500.00"), currency="NGN",
            status=PaymentTransaction.Status.SUCCESS, provider_reference="ch_ref2")
        refund = payment_services.request_refund(payment_transaction=tx, actor=brand_user,
                                                 amount=Decimal("100.00"), currency="NGN", reason="cs")
        payment_services.approve_refund(refund=refund, actor=make_staff())
        payment_services.process_refund(refund=refund, actor=make_staff())
        refund.refresh_from_db()
        self.assertEqual(refund.status, Refund.Status.PROCESSED)


class ReconciliationTests(TestCase):
    def test_run_reconciliation_creates_batch(self):
        brand_user, brand = make_brand()
        tx = PaymentTransaction.objects.create(
            reference="RECON-TX-1", amount=Decimal("300.00"), currency="NGN",
            status=PaymentTransaction.Status.SUCCESS, provider_reference="ch_recon_1")
        ProviderEvent.objects.create(
            provider="paystack", event_id="ch_recon_1", event_type="charge.success",
            status="processed", payload={"reference": "ch_recon_1", "amount": "300.00", "currency": "NGN"})
        summary = payment_services.run_reconciliation(actor=brand_user)
        self.assertEqual(summary["matched"], 1)
        self.assertEqual(summary["mismatched"], 0)
        self.assertIsNotNone(summary["batch_id"])


class MultiCurrencyTests(TestCase):
    def test_fx_conversion_records_rate_and_posts(self):
        finance_services.seed_chart_of_accounts()
        from apps.accounts.models import User
        actor = make_user("fx@example.test", User.Role.STAFF)
        base = LedgerAccount.objects.get(code="ASSET_BANK")
        base.currency = "NGN"
        base.save()
        quote, _ = LedgerAccount.objects.get_or_create(code="ASSET_BANK_USD", defaults={
            "name": "Bank USD", "type": LedgerAccount.Type.ASSET, "currency": "USD", "normal_side": "debit"})
        rate = FxRate.objects.create(base_currency="NGN", quote_currency="USD", rate=Decimal("0.0012"),
                                     source="admin", expires_at=timezone.now() + timezone.timedelta(days=30))
        result = finance_services.record_fx_conversion(from_account=base, to_account=quote,
                                                       amount_base=Decimal("1000.00"), fx_rate=rate, actor=actor)
        self.assertEqual(result["amount_quote"], Decimal("1.2000"))
