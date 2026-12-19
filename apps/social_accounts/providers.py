"""Metric-collection providers (Part 3).

Providers return honest provenance. A provider that is not configured returns
``available=False`` with a reason — it never invents numbers and never labels
manual/demo data as API-verified.
"""
import hashlib
import os


def _result(available, reason="", **metrics):
    base = {"available": available, "reason": reason, "views": None, "likes": None, "comments": None, "shares": None, "source": "api", "verification_status": "verified", "collection_method": "platform_api"}
    base.update(metrics)
    return base


class ManualProvider:
    name = "manual"

    def collect(self, *, url, platform):
        return _result(False, reason="Manual entry only; metrics must be entered by an authorized user.", source="manual", verification_status="manual_unverified", collection_method="manual_entry")


class DemoProvider:
    """Deterministic demo numbers for local development ONLY (explicitly enabled)."""

    name = "demo"

    def collect(self, *, url, platform):
        h = int(hashlib.sha256((url or platform or "demo").encode()).hexdigest()[:8], 16)
        return _result(True, views=500 + h % 5000, likes=50 + h % 500, comments=h % 50, shares=h % 20, source="manual", verification_status="manual_unverified", collection_method="demo_provider")


class PublicPageProvider:
    name = "public_page"

    def collect(self, *, url, platform):
        return _result(False, reason="Public-page collection is not configured (requires an approved, ToS-compliant source).", source="public_observed", verification_status="unverified", collection_method="public_page")


class PlatformApiProvider:
    """Generic platform-API integration point.

    Configure SOCIAL_METRICS_ENDPOINT (URL template with {url}/{platform}) and
    SOCIAL_API_ACCESS_TOKEN to enable. The endpoint must return JSON with
    views/likes/comments/shares. Without configuration this returns unavailable.
    """

    name = "platform_api"

    def collect(self, *, url, platform):
        import json as _json
        import urllib.request
        template = os.environ.get("SOCIAL_METRICS_ENDPOINT", "")
        token = os.environ.get("SOCIAL_API_ACCESS_TOKEN", "")
        if not template or not token:
            return _result(False, reason="Platform API not configured (set SOCIAL_METRICS_ENDPOINT and SOCIAL_API_ACCESS_TOKEN).")
        endpoint = template.format(url=url or "", platform=platform or "")
        req = urllib.request.Request(endpoint, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = _json.loads(resp.read().decode())
        except Exception as exc:
            return _result(False, reason=f"Platform API request failed: {str(exc)[:200]}")
        def num(k):
            v = data.get(k)
            return int(v) if isinstance(v, (int, float)) and v >= 0 else None
        if num("views") is None and num("likes") is None:
            return _result(False, reason="Platform API response contained no recognisable metrics.")
        return _result(True, views=num("views") or 0, likes=num("likes") or 0, comments=num("comments") or 0, shares=num("shares") or 0)


PROVIDERS = {"manual": ManualProvider, "demo": DemoProvider, "public_page": PublicPageProvider, "platform_api": PlatformApiProvider}


def get_provider(name=None):
    name = (name or os.environ.get("SOCIAL_METRICS_PROVIDER", "manual")).lower()
    cls = PROVIDERS.get(name, ManualProvider)
    return cls()


def collect_metrics(*, url, platform, provider=None):
    provider = provider or get_provider()
    return provider.collect(url=url, platform=platform)
