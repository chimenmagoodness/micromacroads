"""Paystack-shaped provider boundary (Part 4 payments)."""
import hashlib
import hmac
import json
import os
import urllib.request
from decimal import Decimal


class PaymentNotConfigured(RuntimeError):
    pass


def provider_status():
    return {"provider": "paystack", "configured": bool(os.environ.get("PAYSTACK_SECRET_KEY", "")), "webhook_signature": "hmac_sha512"}


def verify_webhook(*, raw_body, signature, secret=None):
    secret = secret if secret is not None else os.environ.get("PAYSTACK_SECRET_KEY", "")
    if not secret or not signature:
        return False
    if isinstance(raw_body, str):
        raw_body = raw_body.encode()
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, signature)


def initialize_transaction(*, email, amount, currency="NGN", reference=""):
    secret = os.environ.get("PAYSTACK_SECRET_KEY", "")
    if not secret:
        raise PaymentNotConfigured("PAYSTACK_SECRET_KEY is not configured; no transaction was created and nothing is marked paid.")
    amount_minor = int((Decimal(str(amount)) * 100).to_integral_value())
    payload = {"email": email, "amount": amount_minor, "currency": currency, "reference": reference}
    req = urllib.request.Request("https://api.paystack.co/transaction/initialize", data=json.dumps(payload).encode(),
                                 headers={"Authorization": f"Bearer {secret}", "Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())
