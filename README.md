# micromacro Ads — Part 2

Django 5.2 modular monolith: Django Templates + Tailwind UI, PostgreSQL, Redis, Celery/Celery Beat, DRF API v1. Part 1 UI/structure preserved; Part 2 adds database-backed business workflows.

## Docker (primary way to run)

Prerequisites: Docker + Docker Compose. No host PostgreSQL/Redis needed.

```sh
cp .env.example .env   # then set a unique SECRET_KEY + passwords
docker compose build
docker compose up -d
docker compose ps
docker compose logs -f web
docker compose exec web python manage.py migrate
docker compose exec web python manage.py createsuperuser
docker compose exec -e CELERY_TASK_ALWAYS_EAGER=True web python manage.py test --settings=config.settings.development
docker compose down        # stops containers; data volumes are kept
```

> **Warning:** `docker compose down -v` deletes the PostgreSQL/media volumes and all local data. Do not use it routinely.

Services (see [docs/DOCKER_GUIDE.md](docs/DOCKER_GUIDE.md)): `web` (Django/gunicorn :8000, host 8000), `db` (PostgreSQL 16, internal `db:5432`), `redis` (internal `redis:6379`), `celery_worker`, `celery_beat`. Persistent volumes: `postgres_data`, `media_volume`. Health checks gate `web`/`celery_*` startup.

Tailwind (host, Node 20+): `npm install && npm run css:build` (or `css:dev` to watch).

## Local-only fallback (SQLite tests)

```sh
DJANGO_SETTINGS_MODULE=config.settings.test python3 manage.py test
DJANGO_SETTINGS_MODULE=config.settings.test python3 manage.py check
DJANGO_SETTINGS_MODULE=config.settings.test python3 manage.py makemigrations --check
```

Test settings use in-memory SQLite + eager Celery. Development/production use PostgreSQL via `DATABASE_URL`.

## Roles & permissions

Signup accepts Creator or Brand only — role promotion is server-controlled (Platform Admin via trusted administration / `apps.accounts.services.set_user_role`, audited). Suspended users (`suspended_at`) are blocked in template views and the API. Brand users access only organizations where they hold an active membership with the required permission (`apps/brands/permissions.py`); onboarding now creates an Owner membership. Creators access only their own profiles, social accounts, listings, submissions.

## Workflows implemented (Part 2)

Accounts/profiles/email verification (hashed, expiring tokens; mail failures never mark verified) · Brand organizations, memberships, invitations · Campaigns (draft → pending review → staff-published → paused/full/completed/cancelled/archived) with **immutable participant term snapshots** · **Transactional reservations**: locked campaign row + capacity computed inside `transaction.atomic()`, unique occupying-reservation constraint, idempotency keys, configured hold expiry via Celery Beat, waitlist foundation · Participants/deliverables/submissions with preserved review history (rejection requires a reason; revision requires feedback) · Metric snapshots (manual/unverified labelled; **all** thresholds must be met) · Content marketplace with rights declaration + moderation · Structured licensing (offers/counters/accept → immutable agreement snapshot; a normal license is not a copyright transfer; payment stays unconfirmed) · Brand-scoped CRM pipeline (new→…→won/lost; won = client conversion without duplication) · Proposals (revision history; acceptance creates a campaign **draft only**) · Invoices (Decimal totals, currency consistency; manual payment records labelled manual with recorder/time, never provider-confirmed; idempotent reminders; overdue Celery task) · Messaging (participant-only) + notifications (recipient-scoped, Celery email with logged failures) · Disputes/appeals foundation · Audit log for sensitive actions.

## API

Versioned DRF API at `/api/v1/` (OpenAPI schema `/api/schema/`, Swagger UI `/api/docs/`). See [docs/API.md](docs/API.md). Template views and the API share the same service layer (`apps/*/services.py`).

## Workflows implemented (Part 4)

Part 2 workflows plus: Paystack webhook boundary with real HMAC-SHA512 verification (`verify_paystack_webhook`; configured-only checkout) · `paystack_webhook` route/view · `PaymentTransaction` lifecycle initialized → authorized/captured → success/failed · invoice/license marked paid **only after a verified provider event** (never manual-confirmed) · `Payout` request/approve/pay workflow (staff-gated; paid only after verified provider reference) · double-entry `LedgerAccount`/`LedgerEntry` with per-group debit=credit invariant · escrow custody/release tied to submission approval · creator `Wallet` + `WalletTransaction` (credited only from confirmed payouts/escrow release) · `Partnership`/`Document`/`DocumentSignature` e-signature boundary (`request_signature` requires superuser/admin; recorded only via verified provider reference) · API viewsets: payment-transactions, payouts, ledger-entries, wallets, wallet-transactions, partnerships, fraud-patterns · dashboard pages wired to live querysets for payments/finance/wallet/partnerships/fraud.

## Deferred (Part 5) — not faked

Automated social-platform metric polling beyond manual/configured providers · AI video analysis/OCR/fraud detection (advanced models beyond rule-based foundation) · production social-ownership verification beyond available methods · real outbound email assumed configured via `EMAIL_BACKEND`.

See [docs/PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md), [docs/BUSINESS_RULES.md](docs/BUSINESS_RULES.md), [docs/IMPLEMENTATION_STATUS.md](docs/IMPLEMENTATION_STATUS.md).
