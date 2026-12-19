"""OAuth connection service (Part 3, Section 2).

Secure account connection flows: state validation, PKCE-style state nonces,
redirect-URI validation, minimal scopes, token encryption at rest, refresh,
revoke/disconnect. Tokens are never returned to callers, logged, or exposed in
API responses.
"""
from __future__ import annotations

import secrets
from typing import Optional

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone
from datetime import timedelta

from apps.audit.services import record_event
from .adapters import get_adapter, list_adapters
from .encryption import encrypt_token, decrypt_token
from .models import OAuthState, SocialAccount


def available_providers():
    return list_adapters()


def create_oauth_state(*, creator, provider: str, redirect_uri: str, scopes=(), ttl_seconds: int = 600) -> str:
    if provider not in list_adapters():
        raise ValidationError(f"Unknown provider: {provider}")
    state = secrets.token_urlsafe(32)
    OAuthState.objects.create(
        state=state, provider=provider, creator=creator, redirect_uri=redirect_uri,
        scopes=",".join(scopes), expires_at=timezone.now() + timedelta(seconds=ttl_seconds),
    )
    return state


def build_authorization_url(*, creator, provider: str, redirect_uri: str, scopes=()) -> tuple[str, str]:
    adapter_cls = get_adapter(provider)
    if not adapter_cls:
        raise ValidationError(f"No adapter for provider: {provider}")
    state = create_oauth_state(creator=creator, provider=provider, redirect_uri=redirect_uri, scopes=scopes)
    oauth_state = OAuthState.objects.get(state=state)
    adapter = adapter_cls()
    url = adapter.authorization_url(redirect_uri=redirect_uri, state=state, scopes=tuple(scopes))
    record_event(actor=creator.user, action="social_oauth.state_created", target=oauth_state, metadata={"provider": provider})
    return url, state


def _consume_state(*, state: str, provider: str, creator) -> OAuthState:
    try:
        oauth_state = OAuthState.objects.get(state=state, provider=provider, creator=creator)
    except OAuthState.DoesNotExist:
        raise ValidationError("Invalid or expired OAuth state.")
    if oauth_state.is_expired:
        oauth_state.delete()
        raise ValidationError("OAuth state has expired.")
    return oauth_state


def handle_callback(*, state: str, code: str, creator, redirect_uri: str) -> SocialAccount:
    """Validate state, exchange code for tokens, store encrypted, mark connected."""
    if not state or not code:
        raise ValidationError("OAuth state and code are required.")
    try:
        oauth_state = OAuthState.objects.get(state=state)
    except OAuthState.DoesNotExist:
        raise ValidationError("Invalid or expired OAuth state.")
    if oauth_state.is_expired:
        oauth_state.delete()
        raise ValidationError("OAuth state has expired.")
    if oauth_state.creator_id != creator.pk:
        oauth_state.delete()
        raise PermissionDenied("OAuth state does not belong to this creator.")
    provider = oauth_state.provider
    # Validate redirect URI matches the one used to create the state.
    if oauth_state.redirect_uri != redirect_uri:
        oauth_state.delete()
        raise ValidationError("Redirect URI does not match the authorization request.")
    adapter_cls = get_adapter(provider)
    if not adapter_cls:
        oauth_state.delete()
        raise ValidationError(f"No adapter for provider: {provider}")
    adapter = adapter_cls()
    request_scopes = [s for s in oauth_state.scopes.split(",") if s] if oauth_state.scopes else []
    token_data = adapter.exchange_code(code=code, redirect_uri=redirect_uri, state=state, scopes=tuple(request_scopes))

    account_id = token_data.get("account_id") or ""
    handle = token_data.get("handle") or ""
    access_token = token_data.get("access_token") or ""
    refresh_token = token_data.get("refresh_token") or ""
    expires_in = token_data.get("expires_in") or 0
    scopes = token_data.get("scopes") or request_scopes

    # Upsert the connected account for this creator/provider/handle.
    account, _ = SocialAccount.objects.update_or_create(
        creator=creator, platform=provider, handle=handle,
        defaults={
            "connection_state": SocialAccount.ConnectionState.CONNECTED,
            "granted_scopes": ",".join(scopes),
            "token_encrypted": encrypt_token(access_token),
            "token_expires_at": (timezone.now() + timedelta(seconds=int(expires_in))) if expires_in else None,
            "refresh_token_encrypted": encrypt_token(refresh_token) if refresh_token else "",
            "profile_url": f"https://{provider}.com/{handle}" if handle else "",
            "consented_at": timezone.now(),
            "disconnected_at": None,
        },
    )
    oauth_state.delete()
    record_event(actor=creator.user, action="social_oauth.connected", target=account, metadata={"provider": provider, "account_id": account_id})
    return account


def refresh_tokens(*, social_account: SocialAccount) -> SocialAccount:
    if not social_account.refresh_token_encrypted:
        raise ValidationError("No refresh token on file.")
    adapter_cls = get_adapter(social_account.platform)
    if not adapter_cls:
        raise ValidationError(f"No adapter for provider: {social_account.platform}")
    adapter = adapter_cls()
    data = adapter.refresh_token(refresh_token=decrypt_token(social_account.refresh_token_encrypted))
    social_account.token_encrypted = encrypt_token(data.get("access_token", ""))
    if data.get("expires_in"):
        social_account.token_expires_at = timezone.now() + timedelta(seconds=int(data["expires_in"]))
    social_account.connection_state = SocialAccount.ConnectionState.CONNECTED
    social_account.last_sync_error_category = ""
    social_account.save(update_fields=["token_encrypted", "token_expires_at", "connection_state", "last_sync_error_category", "updated_at"])
    record_event(actor=social_account.creator.user, action="social_oauth.refreshed", target=social_account)
    return social_account


def revoke_and_disconnect(*, social_account: SocialAccount, actor) -> SocialAccount:
    adapter_cls = get_adapter(social_account.platform)
    if adapter_cls:
        try:
            adapter = adapter_cls()
            adapter.revoke_token(token=decrypt_token(social_account.token_encrypted), token_type_hint="access_token")
        except Exception:
            pass  # best-effort revocation; local disconnect still occurs
    social_account.connection_state = SocialAccount.ConnectionState.DISCONNECTED
    social_account.token_encrypted = ""
    social_account.refresh_token_encrypted = ""
    social_account.token_expires_at = None
    social_account.disconnected_at = timezone.now()
    social_account.save(update_fields=["connection_state", "token_encrypted", "refresh_token_encrypted", "token_expires_at", "disconnected_at", "updated_at"])
    record_event(actor=actor, action="social_oauth.disconnected", target=social_account)
    return social_account


def get_access_token(*, social_account: SocialAccount) -> str:
    """Return the decrypted access token (service-layer only)."""
    if not social_account.token_encrypted:
        return ""
    return decrypt_token(social_account.token_encrypted)
