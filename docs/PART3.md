# Part 3: Social metrics, content verification, fraud detection, reputation & analytics

## What's new (Part 3)
- `apps/verification`: ContentVerification (local deterministic checks + optional OpenAI analysis) and SocialVerificationRequest (code-based creator request, staff-only approve/reject — creators can never self-verify; entering a username/code is not proof of ownership until staff approves).
- `apps/fraud_detection`: explainable rule-based FraudAssessment (+ FraudSignals) for submissions and metric snapshots (duplicate URLs across creators, platform-domain mismatch, likes > views, metric spikes, rapid submissions, high rejection rate, missing disclosure, prohibited terms) — flags for human review, never auto-rejects. Staff review via API.
- `apps/reputation`: ReputationProfile with a documented formula (80% submission-approval component + 20% on-time component; null until reviewed history exists).
- `apps/analytics`: PerformanceSnapshot aggregates from each participant's latest metric snapshot (provenance shown per snapshot), refreshed via Celery Beat; campaign/creator analytics endpoints.
- `apps/social_accounts/providers.py`: honest metric providers — ManualProvider (unavailable), DemoProvider (deterministic local dev numbers, labelled manual_unverified), PublicPageProvider (unavailable, requires configuration), PlatformApiProvider (real call only when SOCIAL_METRICS_ENDPOINT + SOCIAL_API_ACCESS_TOKEN set). Never fabricates metrics; never labels manual data API-verified.
- `apps/social_accounts/providers.py`: honest metric providers — ManualProvider (unavailable), DemoProvider (deterministic local dev numbers, labelled manual_unverified), PublicPageProvider (unavailable, requires configuration), PlatformApiProvider (real call only when SOCIAL_METRICS_ENDPOINT + SOCIAL_API_ACCESS_TOKEN set). Never fabricates metrics; never labels manual data API-verified.

## Social account connection (OAuth, token security, adapter contract)
- `apps/social_accounts/models.py`: `SocialAccount` extended with `connection_state` (not_connected / authorization_pending / connected / reauthorization_required / permission_limited / disconnected / error), `granted_scopes`, Fernet-encrypted `token_encrypted` + `refresh_token_encrypted`, `token_expires_at`, `last_sync_at`, `last_sync_error_category`, `ownership_confirmed`/`ownership_method`, `consent_version`/`consented_at`, `disconnected_at`. Provider verification (`verification_status`) is kept separate from platform connection state. Unique constraint on (creator, platform, handle).
- `apps/social_accounts/encryption.py`: Fernet (AES-128-CBC + HMAC-SHA256) at-rest encryption for OAuth tokens, key derived from `SECRET_KEY`. Tokens are encrypted/decrypted only inside the service layer; never returned, logged, or exposed in API responses.
- `apps/social_accounts/adapters.py`: provider-independent `ProviderAdapter` contract (authorization URL, code exchange, refresh, revoke, current account, content lookup, metric retrieval, webhook verification) + `ProviderCapability` registry (`CAPABILITY_REGISTRY`, `ADAPTER_REGISTRY`).
- `apps/social_accounts/adapters_demo.py`: clearly-labeled **demo/mock adapter** (`live_enabled=False`, deterministic stub data, not connected to any real platform) for local development and tests only.
- `apps/social_accounts/oauth_service.py`: secure OAuth flow — one-time state nonce (`OAuthState`) with expiry, redirect-URI validation, code exchange, encrypted token storage, refresh, best-effort revoke/disconnect. Connection state is distinct from ownership verification (creators cannot self-verify; staff approve via `apps/verification`).
- `apps/social_accounts/views.py`/API: `social-accounts` viewset with `connect`, `callback`, `disconnect`, `reauthorize` actions; serializer exposes no token fields.
- `apps/verification`: `SocialVerificationRequest` (creator requests, returns one-time code to display on profile; staff-only approve/reject) and `ContentVerification` (local checks + optional OpenAI).

## API additions (under /api/v1/)
- `social-accounts/` (list own; `connect`, `callback`, `disconnect`, `reauthorize` actions; tokens never exposed)
- `social-verification-requests/` (create → returns one-time code; staff `review`)
- `content-verifications/` (read + `run`)
- `fraud-assessments/` (read, staff-only `review`)
- `reputation-profiles/` (read; own-profile `recompute`)
- `performance-snapshots`, `campaign-analytics`, `creator-analytics` (scoped)

## Docker commands unchanged (see docs/DOCKER_GUIDE.md)
`docker compose build`, `docker compose up -d`, `docker compose exec web python manage.py migrate`, `docker compose exec -e CELERY_TASK_ALWAYS_EAGER=True web python manage.py test --settings=config.settings.development`.

## Deferred still not faked
Real OAuth providers (YouTube/TikTok/Instagram/X) require credentials, approval, and production secrets; only the demo adapter is live. Automated social-platform metric polling beyond manual/configured providers; production social-account ownership verification (manual staff review only); AI video/OCR/transcription beyond optional OpenAI checks; real outbound email assumed configured via `EMAIL_BACKEND`.

## Test results
74 tests pass on SQLite (local) and PostgreSQL (Docker Compose). OpenAPI schema: 0 errors.
