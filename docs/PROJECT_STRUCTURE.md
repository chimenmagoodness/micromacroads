# Project structure (Part 2)

Modular Django monolith. `config/` = settings/processes/URLs/Celery. Templates + Tailwind render the UI; PostgreSQL is the source of truth; Redis = Celery broker.

Per-app pattern: `models.py` (owned records) · `services.py` (transactions, permissions, audit, notifications — the only place business rules live) · `tasks.py` (Celery, where scheduled work exists) · views/forms thin over services. The DRF API (`apps/api/`, mounted `/api/v1/`) and template dashboards call the **same services**.

| App | Owns |
|---|---|
| `accounts` | Custom UUID user (roles, suspension, email_verified), preferences, email-verification tokens, account services |
| `creators` | CreatorProfile + creator dashboard |
| `brands` | BrandProfile, BrandMembership (org roles/permissions), BrandInvitation, brand + platform-admin dashboards |
| `social_accounts` | SocialAccount (platform/handle/URL, verification state separate from user input) |
| `campaigns` | Campaign, CampaignVersion (term snapshots) |
| `reservations` | Reservation (capacity), Participant, WaitlistEntry |
| `deliverables` | Deliverable + review history |
| `submissions` | Submission, SubmissionReview, MetricSnapshot (provenance-labelled) |
| `content_marketplace` | ContentListing, ListingFavorite |
| `licensing` | LicensingRequest/Offer, LicensingAgreement (immutable snapshot) |
| `crm` | Lead (pipeline), Contact, LeadActivity |
| `proposals` | Proposal, line items, revision snapshots |
| `invoices` | Invoice/line items, ManualPaymentRecord (never provider-confirmed), InvoiceReminder |
| `messaging` | Conversation/participants, Message, read states |
| `notifications` | Notification + email task |
| `disputes` | Dispute/appeal foundation |
| `audit` | AuditEvent (actor/action/target/metadata) |
| `api` | DRF v1 serializers/views/permissions/routers, OpenAPI via drf-spectacular |
| `verification` | ContentVerification + SocialVerificationRequest (content checks, staff-only social verification approval) |
| `fraud_detection` | FraudAssessment + FraudSignal (rule-based signals, staff review) |
| `reputation` | ReputationProfile (documented 80%/20% formula) |
| `analytics` | PerformanceSnapshot + campaign/creator analytics |
| `social_accounts/providers.py` | Honest metric providers (manual/demo/public_page/platform_api; no fabricated metrics) |
| `social_accounts` (models, encryption, adapters, oauth_service) | `SocialAccount` with `connection_state`, Fernet-encrypted OAuth tokens, scopes, consent/sync fields; `ProviderAdapter` contract + capability/adapter registry; demo adapter labeled mock-only; OAuth state/callback/refresh/disconnect service |
| `payments` | PaymentTransaction (lifecycle + provider events), Payout (request/approve/pay) — webhook-confirmed state only |
| `finance` | LedgerAccount + LedgerEntry double-entry ledger (per-group debit=credit invariant) |
| `wallet` | Creator Wallet + WalletTransaction (credited only from confirmed payouts/escrow release) |
| `partnerships` | Partnership + Document + DocumentSignature e-signature boundary (superuser/admin request_signature; verified provider reference to record) |
| `support` | Deferred foundation (no duplicate/empty business models created) |
| `public_site` | Public pages + contact inquiries |

Migrations: initial migrations for all Part 2 apps plus `0002` catch-ups for accounts/brands/creators (Part 1 models had outgrown their initial migrations). Custom user model unchanged (UUID PK, email login).
