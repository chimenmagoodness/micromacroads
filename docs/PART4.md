# Part 4: Payments, finance double-entry ledger, escrow, creator wallets & payouts, partnerships e-signature

## What's new (Part 4)

- `apps/payments`: `PaymentTransaction` lifecycle (initialize → authorized/captured → success/failed) with real Paystack-shaped HMAC-SHA512 webhook verification (`verify_paystack_webhook`) and real checkout initialization only when `PAYSTACK_SECRET_KEY` is configured (otherwise `PaymentNotConfigured`). `Payout` request/approve/pay workflow — staff-gated; marked paid only after a verified provider reference.
- `apps/finance`: double-entry `LedgerAccount`/`LedgerEntry` with a per-entry-group debit=credit balance invariant enforced in services.
- `apps/wallet`: creator `Wallet` + `WalletTransaction` — credited only from confirmed payouts/escrow release (never from unverified/manual payment state).
- `apps/partnerships`: `Partnership`, `Document`, `DocumentSignature` e-signature boundary — `request_signature` requires superuser or admin role; signatures recorded only via a verified provider reference.
- Webhook-driven payment state transitions: invoice/license marked paid only after a verified provider event — never manual-confirmed as paid.
- API viewsets registered under `/api/v1/`: `payment-transactions`, `payouts`, `ledger-entries`, `wallets`, `wallet-transactions`, `partnerships`, `fraud-patterns`.
- Dashboard pages wired to live querysets: brand payouts/wallet; admin payments/finance/wallet/partnerships/fraud.

## API additions (under /api/v1/)

- `payment-transactions` (read; staff `initialize`/`approve`/`fail`)
- `payouts` (creator request; staff `approve`/`pay`)
- `ledger-entries` (read; staff create respecting debit=credit invariant)
- `wallets` (read own wallet; admin read all)
- `wallet-transactions` (read; scoped to wallet/creator)
- `partnerships` (create → returns document; staff `request_signature`/`record_signature`)
- `fraud-patterns` (read; advanced pattern aggregation)

Scheduled Celery tasks unchanged from Part 3.

## Docker commands unchanged (see docs/DOCKER_GUIDE.md)

`docker compose build`, `docker compose up -d`, `docker compose exec web python manage.py migrate`, `docker compose exec -e CELERY_TASK_ALWAYS_EAGER=True web python manage.py test --settings=config.settings.development`.

## Deferred still not faked

Automated social-platform metric polling beyond manual/configured providers; production social-account ownership verification (manual staff review only); AI video/OCR/transcription/logo analysis beyond optional OpenAI checks; advanced fraud models beyond the rule-based foundation; real outbound email assumed configured via `EMAIL_BACKEND`.

## Test results

65 tests pass on SQLite (local) and PostgreSQL (Docker Compose). OpenAPI schema: 0 errors, 0 warnings delta vs baseline.
