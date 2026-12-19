# API (v1)

Base: `/api/v1/`. OpenAPI schema: `/api/schema/` · Swagger UI: `/api/docs/`. Auth: session/Basic (DRF defaults); every write endpoint requires an authenticated, active, non-suspended user and role/object checks server-side. Pagination: page-number, 25/page (`count/next/previous/results`). Filtering/search/ordering via django-filter + DRF search. Errors: DRF `{"detail": ...}` / field errors with 400/403/404 as appropriate. Protected fields (ownership, organization, status, totals, balances, payment state, review decisions, verification status) are read-only in serializers — mass assignment is rejected/ignored and business rules run in `apps/*/services.py`, shared with template views.

| Group | Endpoints | Notes |
|---|---|---|
| Creator profiles | `creator-profiles/` | Public list = `is_public`; update own only |
| Social accounts | `social-accounts/` | Own only; verification fields read-only (unverified by default) |
| Brands & team | `brands/`, `brand-memberships/` | Accessible brands only; `brands/{id}/invite-member/`, `brands/accept-invitation/` |
| Campaigns | `campaigns/` | Published public + own-brand; actions `submit-for-review`, `publish` (staff), `pause`, `resume`, `complete`, `archive` |
| Reservations | `reservations/` | Create (idempotency key supported) → `withdraw/approve/reject/cancel`; `join-waitlist` |
| Participants | `participants/` | Read, scoped (creator own / brand org) |
| Deliverables | `deliverables/` | Brand creates for participant; scoped reads |
| Submissions | `submissions/` | Creator creates own; `review` action by brand reviewer (reason required for rejection) |
| Metrics | `metric-snapshots/` | Manual entry, labelled `manual_unverified`; never API-verified in Part 2 |
| Marketplace | `content-listings/` | Published public list; own CRUD; `submit-for-review`, `publish` (staff), `archive`, `favorite` |
| Licensing | `licensing-requests/` | Create (brand), `offer` (counteroffer), `accept` → agreement snapshot, `reject` |
| CRM | `leads/`, `contacts/`, `lead-activities/` | Brand-scoped; `change-stage`, `activity` actions |
| Proposals | `proposals/` | `send`, `accept` (→ campaign draft, `published: false`), `decline` |
| Invoices | `invoices/` | Line items, Decimal totals; `issue`, `manual-payment` (returns `provider_confirmed: false`) |
| Messaging | `conversations/` | Participant-only; `send`, `mark-read`, `messages` (paginated) |
| Notifications | `notifications/` | Recipient-only; `mark-read` |
| Disputes | `disputes/` | Create; `resolve` (staff/admin, decision + reason required) |

## Part 3 additions (social metrics, verification, fraud, reputation, analytics)

| Group | Endpoints | Notes |
|---|---|---|
| Social verification | `social-verification-requests/` | Creator creates (returns a one-time code to display on their profile); staff `review` approves/rejects — creators cannot self-verify |
| Content verification | `content-verifications/` | Read + `run` (local checks + optional OpenAI when AI_ANALYSIS_PROVIDER=openai/OPENAI_API_KEY set); creators/reviewers/staff for own campaigns |
| Fraud assessments | `fraud-assessments/` | Explainable signals; staff `review` only |
| Reputation | `reputation-profiles/` | Read; own-profile `recompute` (documents formula) |
| Analytics | `performance-snapshots/`, `campaign-analytics/`, `creator-analytics/` | Scoped; totals from each participant's latest metric snapshot |

## Part 4 additions (payments, finance, wallet, partnerships, advanced fraud)

| Group | Endpoints | Notes |
|---|---|---|
| Payment transactions | `payment-transactions/` | Lifecycle; staff `initialize`/`approve`/`fail`; state changes only via verified provider event |
| Payouts | `payouts/` | Creator request; staff `approve`/`pay`; paid only after verified provider reference |
| Ledger entries | `ledger-entries/` | Read; staff create respecting per-group debit=credit invariant |
| Wallets | `wallets/` | Read own wallet; admin read all |
| Wallet transactions | `wallet-transactions/` | Read; scoped to wallet/creator |
| Partnerships | `partnerships/` | Create → returns document; staff `request_signature`/`record_signature`; verified provider reference to record |
| Fraud patterns | `fraud-patterns/` | Read; advanced pattern aggregation |


Health: `GET /healthz/` (DB connectivity).
