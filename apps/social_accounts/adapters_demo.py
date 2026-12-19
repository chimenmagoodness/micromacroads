"""Demo / mock provider adapter (NOT a live integration).

Clearly labeled for local development and tests only. Returns deterministic
stub data; never claims provider verification or real API access.
"""
from __future__ import annotations

from typing import Any, Dict

from .adapters import ProviderAdapter, ProviderCapability, register_provider, register_adapter


class DemoAdapter(ProviderAdapter):
    name = "demo"
    display_name = "Demo provider (mock, local dev only)"
    capability = ProviderCapability(
        oauth_flow=True,
        scopes=("profile.read", "metrics.read"),
        supported_content_types=("video", "post", "story"),
        supported_metrics=("views", "likes", "comments", "shares"),
        api_access_required=False,
        webhook_support=False,
        token_refresh=True,
        known_limitations=("Deterministic stub data; not connected to any real platform.", "No live OAuth provider."),
        capability_verified_at="2026-12-16",
        live_enabled=False,
    )

    def authorization_url(self, *, redirect_uri: str, state: str, scopes=(), **extra) -> str:
        return f"{redirect_uri}?demo=1&state={state}&scopes={','.join(scopes)}"

    def exchange_code(self, *, code: str, redirect_uri: str, state: str, scopes=()) -> Dict[str, Any]:
        return {
            "access_token": "demo_access_token",
            "refresh_token": "demo_refresh_token",
            "expires_in": 3600,
            "scopes": list(scopes or ()),
            "account_id": "demo_account_123",
            "handle": "@demo_creator",
        }

    def refresh_token(self, *, refresh_token: str) -> Dict[str, Any]:
        return {"access_token": "demo_access_token_refreshed", "expires_in": 3600}

    def revoke_token(self, *, token: str, token_type_hint: str = "access_token") -> bool:
        return True

    def current_account(self, *, access_token: str) -> Dict[str, Any]:
        return {"account_id": "demo_account_123", "handle": "@demo_creator", "display_name": "Demo Creator"}

    def content_lookup(self, *, access_token: str, content_id: str) -> Dict[str, Any]:
        return {"content_id": content_id, "platform": "demo", "owner_account_id": "demo_account_123", "status": "available"}

    def metric_retrieval(self, *, access_token: str, content_id: str) -> Dict[str, Any]:
        return {
            "content_id": content_id,
            "views": None,
            "likes": None,
            "comments": None,
            "shares": None,
            "unavailable": True,
            "reason": "Demo provider does not expose real metrics.",
        }

    def verify_webhook(self, *, payload: bytes, signature: str, secret: str) -> bool:
        return False


register_provider("demo", DemoAdapter.capability)
register_adapter("demo", DemoAdapter)
