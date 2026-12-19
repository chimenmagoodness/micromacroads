# Social integrations (Part 3)

## Supported providers & capability matrix

| Provider | OAuth flow | Scopes | Metrics | Webhooks | Token refresh | Live enabled | Notes |
|---|---|---|---|---|---|---|---|
| `demo` | Yes (stub) | profile.read, metrics.read | views/likes/comments/shares (returned unavailable) | No | Yes | No | **Mock/test only** — deterministic stub data, not connected to any real platform. Use for local development and tests. |
| YouTube | — | — | — | — | — | No | Not implemented (requires credentials + approval). |
| TikTok | — | — | — | — | — | No | Not implemented. |
| Instagram/Meta | — | — | — | — | — | No | Not implemented. |
| X | — | — | — | — | — | No | Not implemented. |

No provider besides `demo` is live. Do not treat the demo adapter as a real integration.

## OAuth setup

1. Register an OAuth app with the provider and obtain a client ID / client secret.
2. Set provider credentials via environment variables (see `docs/DOCKER_GUIDE.md` and `.env.example`). Never commit secrets.
3. Implement a `ProviderAdapter` subclass (see `apps/social_accounts/adapters.py`) and register it in `ADAPTER_REGISTRY` + `CAPABILITY_REGISTRY` with `live_enabled=True` only after credentials and API access are configured and tested.
4. The redirect URI used to create the OAuth state must match the URI passed to the provider callback; mismatches are rejected.

## Required credentials & scopes

Credentials and scopes are provider-specific and must come from environment variables. Request minimal scopes and explain consent to the creator. Scopes granted are stored on `SocialAccount.granted_scopes`; tokens are never exposed in API responses.

## Token security

- OAuth access/refresh tokens are encrypted at rest with Fernet (AES-128-CBC + HMAC-SHA256), key derived from `SECRET_KEY`.
- Encryption/decryption happens only inside `apps/social_accounts/encryption.py` (the service layer).
- Tokens are never logged, never included in audit metadata, never returned in API responses, and never exposed to frontend JavaScript.
- `SocialAccount.token_encrypted` / `refresh_token_encrypted` are write-internal fields, excluded from the serializer.

## Disconnect / revocation

- `disconnect` revokes the token best-effort via the provider adapter, then marks `connection_state = disconnected`, clears encrypted tokens, and records `disconnected_at`.
- Respect provider deletion/permission changes and Creator consent withdrawal.

## Sandbox / test credential setup

Use the `demo` provider (registered automatically) for local development and tests. It returns deterministic stub data and is explicitly labeled mock-only; it never claims provider verification or real API access. Set `SOCIAL_METRICS_PROVIDER=demo` (default) for metric collection in dev.

## Known limitations

- Only the demo adapter is live; all other providers require credentials, approval, and implementation of their `ProviderAdapter`.
- Connection state is distinct from ownership verification: OAuth success is not a verified badge. Ownership verification is staff-approved via `apps/verification` (one-time code displayed on the creator's profile).
- Automated social-platform metric polling beyond manual/configured providers is deferred.
