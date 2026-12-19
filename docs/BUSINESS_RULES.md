# Business rules

## Campaign lifecycle
`draft → pending_review → published → paused ⇄ published → completed/full → cancelled/archived`. Publication requires staff/admin review and readiness: title, brand, capacity ≥ 1, 3-letter currency, reward > 0, budget ≥ reward × capacity (when budget set), ≥1 deliverable template, submission deadline, sane application window. Brands create/submit; staff publish.

## Campaign term snapshots (immutability)
On publish, `CampaignVersion v1` snapshots reward/currency, deliverables, minimum views/likes/comments/shares, deadlines, content rules and licensing terms. Material changes after that create `v2, v3, …` for future joiners. Each `Reservation`/`Participant` stores the snapshot accepted at join time and never sees retroactive reward/qualification changes.

## Reservation capacity accounting
*Occupying* statuses: `active` (temporary hold), `submitted`, `under_review`, `approved`. *Released*: `rejected`, `cancelled`, `expired`, `withdrawn` (pre-approval only). `available = max_capacity − occupying`; `approved` permanently occupies (even after completion/payment). One occupying reservation per creator per campaign (DB partial unique constraint). Capacity is computed **inside** `transaction.atomic()` after `select_for_update()` on the campaign row; repeated requests with the same idempotency key (or an existing occupying reservation) return the original record. Frontend disabling is never relied upon.

## Reservation lifecycle
Reserve → `active` with `expires_at = now + reservation_hold_hours` (default 48h) → brand `approve` (permanent) or creator submit (→ `submitted`, hold stops expiring) or brand reject / creator withdraw / brand cancel (→ released). Celery Beat expires overdue `active` holds every minute, releasing capacity and reopening a `full` campaign. Waitlist entries are recorded when full.

## Deliverables, submissions & review
Deliverables are created per participant from campaign templates. Creators submit URL/file references only for their own deliverables (uploads: extension allow-list + size cap, stored never executed). Review decisions (`approved`, `revision_requested`, `rejected`, `under_review`, `escalated`) are appended to immutable history; rejection requires a reason, revision requires feedback. Disputes/appeals are available (`apps/disputes`).

## Performance qualification (separate from content approval)
Metric snapshots store views/likes/comments/shares with source/provenance. Part 2 entry is **manual/unverified** (never labelled API-verified). A participant qualifies only when the latest snapshot meets **every** non-zero campaign minimum — views alone never qualify.

## Content licensing
Marketplace listings require a creator rights declaration (not legal proof) and staff moderation before publishing. Licensing requests capture usage type (organic / paid ad / creator-authorized ad / IP transfer), platforms, territory, duration, editing, exclusivity, price. Offers/counter-offers preserve negotiation history; acceptance creates an immutable `LicensingAgreement` snapshot. A normal license is **not** a copyright transfer. `payment_confirmed` remains false until a real provider integration (Part 3) confirms payment; protected content is never exposed merely because a request exists.

## CRM & proposals
CRM is brand-scoped; pipeline `new → contacted → interested → proposal_sent → negotiation → won/lost`. Moving to `won` converts the same lead record to a client (no duplicates). Proposals have line items, tax, validity, revision snapshots and expiry (Celery). Acceptance converts to a campaign **draft only** — never auto-published.

## Invoices & manual payments
Decimal line-item totals; line-item currency must match the invoice currency. `outstanding = total − manual payments`. Manual payment records record amount/currency/recorder/time/reference and are **labelled manual, never provider-confirmed** (`is_provider_confirmed=False`). Invoice revenue is not collected cash until a real provider confirms. Overdue status and reminders run via Celery; reminders are idempotent per invoice/type/period.

## Payments, ledger, wallets & payouts (Part 4)
`PaymentTransaction` lifecycle: initialize → authorized/captured → success/failed; checkout initialization is configured-only (Paystack `PAYSTACK_SECRET_KEY`), otherwise `PaymentNotConfigured`. Invoice/license is marked paid **only after a verified provider webhook event** — never manual-confirmed. `Payout` request/approve/pay is staff-gated and paid only after a verified provider reference. Double-entry `LedgerAccount`/`LedgerEntry` enforces per-entry-group debit=credit invariant; every credit has a matching debit. Creator `Wallet` + `WalletTransaction` are credited only from confirmed payouts/escrow release. `Partnership`/`Document`/`DocumentSignature`: `request_signature` requires superuser or admin role; signatures are recorded only via a verified provider reference.

## Messaging, notifications, audit
Only conversation participants can read/send. Notifications are recipient-scoped with email delivery status; failures are logged and stored, never silently discarded. Sensitive actions (role/suspension changes, publication/term versioning, reservation decisions, submission reviews, licensing acceptance, invoice/manual-payment events, dispute decisions) write `AuditEvent` rows (actor/action/target/timestamp/safe metadata; never secrets).
