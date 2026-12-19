"""Provider-independent social adapter contract (Part 3, Section 1).

Adapters are the only place provider-specific OAuth/API calls live. All adapters
return normalized structures; unsupported metrics are represented explicitly as
unavailable rather than fabricated. Demo/mock adapters are clearly labeled and
are NOT live provider integrations.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional


@dataclass(frozen=True)
class ProviderCapability:
    oauth_flow: bool = False
    scopes: tuple[str, ...] = ()
    supported_content_types: tuple[str, ...] = ()
    supported_metrics: tuple[str, ...] = ()
    api_access_required: bool = False
    webhook_support: bool = False
    token_refresh: bool = False
    known_limitations: tuple[str, ...] = ()
    capability_verified_at: str = ""
    live_enabled: bool = False


class ProviderAdapter:
    """Base contract every provider adapter must satisfy."""

    name: str = "base"
    display_name: str = "Base provider"
    capability: ProviderCapability = ProviderCapability()

    # --- OAuth ---------------------------------------------------------
    def authorization_url(self, *, redirect_uri: str, state: str, scopes: tuple[str, ...] = (), **extra) -> str:
        raise NotImplementedError

    def exchange_code(self, *, code: str, redirect_uri: str, state: str) -> Dict[str, Any]:
        """Return {access_token, refresh_token, expires_in, scopes, account_id, handle}."""
        raise NotImplementedError

    def refresh_token(self, *, refresh_token: str) -> Dict[str, Any]:
        raise NotImplementedError

    def revoke_token(self, *, token: str, token_type_hint: str = "access_token") -> bool:
        raise NotImplementedError

    # --- Account / content / metrics -----------------------------------
    def current_account(self, *, access_token: str) -> Dict[str, Any]:
        raise NotImplementedError

    def content_lookup(self, *, access_token: str, content_id: str) -> Dict[str, Any]:
        raise NotImplementedError

    def metric_retrieval(self, *, access_token: str, content_id: str) -> Dict[str, Any]:
        """Return normalized metrics; unavailable metrics are None + reason."""
        raise NotImplementedError

    def verify_webhook(self, *, payload: bytes, signature: str, secret: str) -> bool:
        raise NotImplementedError


# Capability registry: provider_id -> ProviderCapability
CAPABILITY_REGISTRY: Dict[str, ProviderCapability] = {}


def register_provider(provider_id: str, capability: ProviderCapability) -> None:
    CAPABILITY_REGISTRY[provider_id] = capability


def get_capability(provider_id: str) -> Optional[ProviderCapability]:
    return CAPABILITY_REGISTRY.get(provider_id)


def list_providers() -> Dict[str, ProviderCapability]:
    return dict(CAPABILITY_REGISTRY)


# Adapter instance registry: provider_id -> ProviderAdapter subclass
ADAPTER_REGISTRY: Dict[str, type[ProviderAdapter]] = {}


def register_adapter(provider_id: str, adapter_cls: type[ProviderAdapter]) -> None:
    ADAPTER_REGISTRY[provider_id] = adapter_cls


def get_adapter(provider_id: str) -> Optional[type[ProviderAdapter]]:
    return ADAPTER_REGISTRY.get(provider_id)


def list_adapters() -> Dict[str, type[ProviderAdapter]]:
    return dict(ADAPTER_REGISTRY)
