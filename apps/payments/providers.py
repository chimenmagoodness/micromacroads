"""Provider-independent payment architecture (Part 4, Section B).

Adapters are the only place provider-specific payment API calls live. Every adapter
returns normalized result dataclasses. Unsupported operations raise
``NotSupportedError``. Capability flags gate UI availability: a feature must not
appear merely because an abstract interface exists.

Live provider integration (Paystack) is guarded by configuration and is NOT active
unless the required credentials are present. A deterministic MockProvider is provided
for local development and automated tests; it is explicitly labeled mock-only and is
NOT a live integration.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import urllib.request
from dataclasses import dataclass, field, replace
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, Optional

import json as _json

TWO_PLACES = Decimal("0.01")


def _q(amount):
    return Decimal(str(amount)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


class NotSupportedError(NotImplementedError):
    """Raised by a provider for an operation it does not support."""


@dataclass(frozen=True)
class ProviderCapability:
    provider_id: str
    display_name: str
    supports_initialize: bool = False
    supports_verify: bool = False
    supports_fetch_status: bool = False
    supports_refund: bool = False
    supports_payout: bool = False
    supports_webhook: bool = False
    supported_currencies: tuple[str, ...] = ("NGN",)
    supported_countries: tuple[str, ...] = ("NG",)
    test_mode: bool = True
    live_enabled: bool = False
    webhook_signature_algorithm: str = ""
    known_limitations: tuple[str, ...] = ()
    documentation_url: str = ""
    date_checked: str = ""


@dataclass(frozen=True)
class PaymentInitResult:
    provider_reference: str
    checkout_url: Optional[str]
    reference: str
    status: str  # initiated / pending
    amount: Decimal
    currency: str
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PaymentVerifyResult:
    status: str  # success / failed / pending
    amount: Decimal
    currency: str
    provider_reference: str
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PayoutResult:
    provider_reference: str
    status: str  # pending / success / failed
    amount: Decimal
    currency: str
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RefundResult:
    provider_reference: str
    status: str  # pending / success / failed
    amount: Decimal
    currency: str
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class WebhookResult:
    event_id: str
    event_type: str
    status: str
    verified: bool
    raw: Dict[str, Any] = field(default_factory=dict)


class PaymentProvider:
    """Abstract contract every payment provider adapter must satisfy."""

    capability: ProviderCapability

    def initialize_payment(self, *, amount, currency, reference, email, metadata=None, callback_url=None) -> PaymentInitResult:
        raise NotSupportedError("initialize_payment not supported by this provider.")

    def verify_payment(self, *, reference, provider_reference=None) -> PaymentVerifyResult:
        raise NotSupportedError("verify_payment not supported by this provider.")

    def fetch_transaction_status(self, *, provider_reference) -> PaymentVerifyResult:
        raise NotSupportedError("fetch_transaction_status not supported by this provider.")

    def refund(self, *, provider_reference, amount, currency, reference) -> RefundResult:
        raise NotSupportedError("refund not supported by this provider.")

    def create_payout(self, *, amount, currency, recipient_reference, reference, metadata=None) -> PayoutResult:
        raise NotSupportedError("create_payout not supported by this provider.")

    def fetch_payout_status(self, *, provider_reference) -> PayoutResult:
        raise NotSupportedError("fetch_payout_status not supported by this provider.")

    def verify_webhook(self, *, raw_body, signature, secret=None) -> bool:
        raise NotSupportedError("verify_webhook not supported by this provider.")

    def normalize_webhook(self, *, raw_body, signature, secret=None) -> WebhookResult:
        """Verify signature and return a normalized internal domain event."""
        raise NotSupportedError("normalize_webhook not supported by this provider.")

    def is_currency_supported(self, currency: str) -> bool:
        return currency.upper() in [c.upper() for c in self.capability.supported_currencies]

    def is_country_supported(self, country: str) -> bool:
        return country.upper() in [c.upper() for c in self.capability.supported_countries]


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

PROVIDER_REGISTRY: Dict[str, type[PaymentProvider]] = {}


def register_provider(provider_id: str, provider_cls: type[PaymentProvider]) -> None:
    PROVIDER_REGISTRY[provider_id] = provider_cls


def get_provider(provider_id: str) -> Optional[type[PaymentProvider]]:
    return PROVIDER_REGISTRY.get(provider_id)


def list_providers() -> Dict[str, type[PaymentProvider]]:
    return dict(PROVIDER_REGISTRY)


def provider_capabilities() -> Dict[str, ProviderCapability]:
    return {pid: cls.capability for pid, cls in PROVIDER_REGISTRY.items()}


def default_provider_id() -> str:
    return os.environ.get("PAYMENT_DEFAULT_PROVIDER", "mock")


# ---------------------------------------------------------------------------
# Mock provider (local development and tests only — NOT a live integration)
# ---------------------------------------------------------------------------

class MockProvider(PaymentProvider):
    """Deterministic mock payment provider for local development and tests.

    Returns canned results. Never contacts a real network. Labeled mock-only.
    """

    capability = ProviderCapability(
        provider_id="mock",
        display_name="Mock provider (test/local only)",
        supports_initialize=True,
        supports_verify=True,
        supports_fetch_status=True,
        supports_refund=True,
        supports_payout=True,
        supports_webhook=True,
        supported_currencies=("NGN", "USD", "GBP"),
        supported_countries=("NG", "US", "GB"),
        test_mode=True,
        live_enabled=False,
        webhook_signature_algorithm="hmac_sha256_mock",
        known_limitations=(
            "Deterministic stub data; not connected to any real payment network.",
            "Success/failure derived from the payment reference string.",
            "Not suitable for production or real money movement.",
        ),
        documentation_url="https://micromacroads.example.test/docs/mock-provider",
        date_checked="2026-12-16",
    )

    def initialize_payment(self, *, amount, currency, reference, email, metadata=None, callback_url=None) -> PaymentInitResult:
        if not self.is_currency_supported(currency):
            raise NotSupportedError(f"Currency {currency} not supported by mock provider.")
        provider_reference = f"mock_ch_{reference}"
        checkout_url = f"https://mock.pay.example.test/checkout/{provider_reference}"
        status = "failed" if "fail" in reference.lower() else "initiated"
        return PaymentInitResult(
            provider_reference=provider_reference,
            checkout_url=checkout_url,
            reference=reference,
            status=status,
            amount=_q(amount),
            currency=currency,
            raw={"provider": "mock", "email": email, "metadata": metadata or {}},
        )

    def verify_payment(self, *, reference, provider_reference=None) -> PaymentVerifyResult:
        provider_reference = provider_reference or f"mock_ch_{reference}"
        status = "failed" if "fail" in reference.lower() else "success"
        return PaymentVerifyResult(
            status=status, amount=Decimal("0"), currency="NGN",
            provider_reference=provider_reference,
            raw={"provider": "mock", "reference": reference},
        )

    def fetch_transaction_status(self, *, provider_reference) -> PaymentVerifyResult:
        return self.verify_payment(reference=provider_reference, provider_reference=provider_reference)

    def refund(self, *, provider_reference, amount, currency, reference) -> RefundResult:
        return RefundResult(
            provider_reference=f"mock_ref_{provider_reference}", status="success",
            amount=_q(amount), currency=currency,
            raw={"provider": "mock", "original": provider_reference},
        )

    def create_payout(self, *, amount, currency, recipient_reference, reference, metadata=None) -> PayoutResult:
        return PayoutResult(
            provider_reference=f"mock_tr_{reference}", status="success",
            amount=_q(amount), currency=currency,
            raw={"provider": "mock", "recipient": recipient_reference},
        )

    def fetch_payout_status(self, *, provider_reference) -> PayoutResult:
        return PayoutResult(
            provider_reference=provider_reference, status="success",
            amount=Decimal("0"), currency="NGN",
            raw={"provider": "mock"},
        )

    def verify_webhook(self, *, raw_body, signature, secret=None) -> bool:
        expected = hmac.new(b"mock_secret", raw_body if isinstance(raw_body, bytes) else raw_body.encode(),
                            hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature or "")

    def normalize_webhook(self, *, raw_body, signature, secret=None) -> WebhookResult:
        verified = self.verify_webhook(raw_body=raw_body, signature=signature, secret=secret)
        try:
            payload = _json.loads(raw_body if isinstance(raw_body, str) else raw_body.decode())
        except Exception:
            payload = {}
        event_id = str(payload.get("event", "mock_event"))
        return WebhookResult(
            event_id=event_id, event_type=payload.get("event", "mock.event"),
            status="success" if verified else "rejected", verified=verified, raw=payload,
        )


register_provider("mock", MockProvider)


# ---------------------------------------------------------------------------
# Paystack provider (live, guarded by configuration)
# ---------------------------------------------------------------------------

class PaystackProvider(PaymentProvider):
    """Paystack adapter for NGN workflows (intended Nigerian market).

    Live only when PAYSTACK_SECRET_KEY is configured. Endpoints and behavior follow
    the official Paystack API; nothing is faked. If credentials are absent, every
    operation raises PaymentNotConfigured so the failure is explicit, never silent.
    """

    capability = ProviderCapability(
        provider_id="paystack",
        display_name="Paystack",
        supports_initialize=True,
        supports_verify=True,
        supports_fetch_status=True,
        supports_refund=True,
        supports_payout=True,
        supports_webhook=True,
        supported_currencies=("NGN",),
        supported_countries=("NG",),
        test_mode=True,
        live_enabled=False,  # flipped to True only when secret key present
        webhook_signature_algorithm="hmac_sha512",
        known_limitations=(
            "Requires PAYSTACK_SECRET_KEY; otherwise all operations raise PaymentNotConfigured.",
            "Standard Paystack accounts may not support regulated escrow/custody or every marketplace payout structure.",
            "NGN is the primary supported currency; other currencies require Paystack support for the account.",
        ),
        documentation_url="https://paystack.com/docs/api",
        date_checked="2026-12-16",
    )

    def __init__(self):
        from .services_provider import PaymentNotConfigured
        self._PaymentNotConfigured = PaymentNotConfigured
        self._configured = bool(os.environ.get("PAYSTACK_SECRET_KEY", ""))
        # ProviderCapability is not a dataclass; set the flag directly on the instance.
        self.capability = ProviderCapability(
            provider_id=self.capability.provider_id,
            display_name=self.capability.display_name,
            supports_initialize=self.capability.supports_initialize,
            supports_verify=self.capability.supports_verify,
            supports_fetch_status=self.capability.supports_fetch_status,
            supports_refund=self.capability.supports_refund,
            supports_payout=self.capability.supports_payout,
            supports_webhook=self.capability.supports_webhook,
            supported_currencies=self.capability.supported_currencies,
            supported_countries=self.capability.supported_countries,
            test_mode=self.capability.test_mode,
            live_enabled=self._configured,
            webhook_signature_algorithm=self.capability.webhook_signature_algorithm,
            known_limitations=self.capability.known_limitations,
            documentation_url=self.capability.documentation_url,
            date_checked=self.capability.date_checked,
        )

    def _require_configured(self):
        if not self._configured:
            raise self._PaymentNotConfigured(
                "PAYSTACK_SECRET_KEY is not configured; no payment was created and nothing is marked paid."
            )

    def _base_url(self):
        return "https://api.paystack.co"

    def _headers(self):
        return {"Authorization": f"Bearer {os.environ.get('PAYSTACK_SECRET_KEY', '')}",
                "Content-Type": "application/json"}

    def initialize_payment(self, *, amount, currency, reference, email, metadata=None, callback_url=None) -> PaymentInitResult:
        self._require_configured()
        if currency.upper() != "NGN":
            raise NotSupportedError(f"Paystack adapter currently supports NGN only; {currency} requested.")
        from .services_provider import initialize_transaction
        result = initialize_transaction(email=email, amount=amount, currency=currency, reference=reference)
        data = result.get("data", result) if isinstance(result, dict) else {}
        provider_reference = str(data.get("reference", reference))
        access_code = data.get("access_code")
        checkout_url = data.get("authorization_url") or (f"https://checkout.paystack.com/{access_code}" if access_code else None)
        status = "initiated" if data.get("status") is not False else "failed"
        return PaymentInitResult(
            provider_reference=provider_reference, checkout_url=checkout_url, reference=reference,
            status=status, amount=_q(amount), currency=currency,
            raw={"provider": "paystack", "data": data},
        )

    def verify_payment(self, *, reference, provider_reference=None) -> PaymentVerifyResult:
        self._require_configured()
        import urllib.request as _urlreq
        ref = provider_reference or reference
        url = f"{self._base_url()}/transaction/verify/{ref}"
        req = _urlreq.Request(url, headers=self._headers(), method="GET")
        try:
            with _urlreq.urlopen(req, timeout=30) as resp:
                data = _json.loads(resp.read().decode())
        except Exception as exc:
            return PaymentVerifyResult(status="pending", amount=Decimal("0"), currency="NGN",
                                       provider_reference=ref, raw={"error": str(exc)[:200]})
        tx = data.get("data", {}) if isinstance(data, dict) else {}
        status = tx.get("status", "pending")
        amount = Decimal(str(tx.get("amount", 0))) / Decimal(100)
        currency = tx.get("currency", "NGN")
        return PaymentVerifyResult(status=status, amount=amount, currency=currency,
                                   provider_reference=str(tx.get("reference", ref)), raw={"provider": "paystack", "data": tx})

    def fetch_transaction_status(self, *, provider_reference) -> PaymentVerifyResult:
        return self.verify_payment(reference=provider_reference, provider_reference=provider_reference)

    def refund(self, *, provider_reference, amount, currency, reference) -> RefundResult:
        self._require_configured()
        if currency.upper() != "NGN":
            raise NotSupportedError(f"Paystack adapter currently supports NGN only; {currency} requested.")
        import urllib.request as _urlreq
        payload = _json.dumps({"transaction": provider_reference, "amount": int(_q(amount) * 100)}).encode()
        req = _urlreq.Request(f"{self._base_url()}/refund", data=payload, headers=self._headers(), method="POST")
        try:
            with _urlreq.urlopen(req, timeout=30) as resp:
                data = _json.loads(resp.read().decode())
        except Exception as exc:
            return RefundResult(provider_reference=f"refund_{provider_reference}", status="failed",
                                amount=_q(amount), currency=currency,
                                raw={"error": str(exc)[:200]})
        ref = data.get("data", {}).get("reference", f"refund_{provider_reference}") if isinstance(data, dict) else f"refund_{provider_reference}"
        status = "success" if (isinstance(data, dict) and data.get("status")) else "failed"
        return RefundResult(provider_reference=str(ref), status=status, amount=_q(amount), currency=currency,
                            raw={"provider": "paystack", "data": data})

    def create_payout(self, *, amount, currency, recipient_reference, reference, metadata=None) -> PayoutResult:
        self._require_configured()
        if currency.upper() != "NGN":
            raise NotSupportedError(f"Paystack adapter currently supports NGN only; {currency} requested.")
        import urllib.request as _urlreq
        payload = _json.dumps({
            "source": "balance",
            "amount": int(_q(amount) * 100),
            "recipient": recipient_reference,
            "reference": reference,
            "currency": currency,
        }).encode()
        req = _urlreq.Request(f"{self._base_url()}/transfer", data=payload, headers=self._headers(), method="POST")
        try:
            with _urlreq.urlopen(req, timeout=30) as resp:
                data = _json.loads(resp.read().decode())
        except Exception as exc:
            return PayoutResult(provider_reference=f"transfer_{reference}", status="failed",
                                amount=_q(amount), currency=currency, raw={"error": str(exc)[:200]})
        tr = data.get("data", {}) if isinstance(data, dict) else {}
        return PayoutResult(
            provider_reference=str(tr.get("reference", reference)), status=tr.get("status", "pending"),
            amount=_q(amount), currency=currency, raw={"provider": "paystack", "data": tr},
        )

    def fetch_payout_status(self, *, provider_reference) -> PayoutResult:
        self._require_configured()
        import urllib.request as _urlreq
        url = f"{self._base_url()}/transfer/{provider_reference}"
        req = _urlreq.Request(url, headers=self._headers(), method="GET")
        try:
            with _urlreq.urlopen(req, timeout=30) as resp:
                data = _json.loads(resp.read().decode())
        except Exception as exc:
            return PayoutResult(provider_reference=provider_reference, status="failed",
                                amount=Decimal("0"), currency="NGN", raw={"error": str(exc)[:200]})
        tr = data.get("data", {}) if isinstance(data, dict) else {}
        return PayoutResult(provider_reference=str(tr.get("reference", provider_reference)),
                            status=tr.get("status", "pending"), amount=Decimal("0"), currency="NGN",
                            raw={"provider": "paystack", "data": tr})

    def verify_webhook(self, *, raw_body, signature, secret=None) -> bool:
        from .services_provider import verify_webhook
        return verify_webhook(raw_body=raw_body, signature=signature, secret=secret)

    def normalize_webhook(self, *, raw_body, signature, secret=None) -> WebhookResult:
        verified = self.verify_webhook(raw_body=raw_body, signature=signature, secret=secret)
        try:
            payload = _json.loads(raw_body if isinstance(raw_body, str) else raw_body.decode())
        except Exception:
            payload = {}
        event = payload.get("event", "paystack.event")
        data = payload.get("data", {}) if isinstance(payload, dict) else {}
        return WebhookResult(
            event_id=str(data.get("reference", payload.get("event", ""))),
            event_type=event, status="success" if verified else "rejected",
            verified=verified, raw={"event": event, "data": {k: v for k, v in data.items() if k not in ("card", "customer")}},
        )


register_provider("paystack", PaystackProvider)
