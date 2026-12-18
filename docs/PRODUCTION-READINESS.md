# Production Readiness Checklist

This checklist tracks the work required to run ZenPOS for a real client
operating a **supermarket + restaurant** from a self-hosted cloud VPS
(Docker Compose: Nginx + React SPA + Django/DRF API + PostgreSQL, no
Vercel/Render/Neon). It records what is **done**, what is **pending**, and
what is **blocked** on physical hardware, live payment credentials, client
configuration or manual acceptance testing.

Status is based on repository implementation and automated checks as of
2026-12-18. A checked item is not a substitute for client-environment
acceptance. The final GO decision remains conditional on the handover checklist
and successful rehearsal on the client's own VPS, data and hardware.

Status legend:

- `[x]` implemented and covered by automated regression tests (or verified
  configuration for deployment assets)
- `[ ]` pending
- `[!]` blocked on something outside the repository (hardware, credentials,
  client sign-off, live third-party service)

Every implemented feature ships with backend and/or frontend regression tests
in the same commit. Tenant/branch isolation and role-based permissions are
enforced on every new endpoint.

---

## Phase 1 — Restaurant workflows

### 1.1 Table transfers with occupied-table validation
- [x] `POST /api/v2/restaurant-orders/{id}/transfer/` moves an unbilled dine-in
      order to another active table in the same department.
- [x] Destination table is row-locked and refused when occupied by another
      open tab; source table is freed atomically.
- [x] Audit log records old and new table; permission `restaurant.orders.create`.

### 1.2 Split bills (items / customers / amount)
- [x] Split tender on restaurant checkout (`SPLIT` payment method: multiple
      cash legs plus an M-Pesa leg for the remaining whole-shilling balance).
- [x] Split bill by items into named bills (`bills`), each with its own sale,
      receipt and payment status: `POST restaurant-orders/{id}/split-bills/`
      (`mode=ITEMS` with per-line quantities, or `mode=EVEN` with `count`).
- [x] Split by customer names attached to each bill (`customer_name`).
- [x] Split by amount is delivered through split-tender legs (each guest's
      amount recorded as a cash leg or an M-Pesa leg) or by item allocation;
      per-bill settlement via `POST restaurant-orders/{id}/bills/{bill_id}/checkout/`.
- [x] Occupied-table state stays true until every split bill is settled.
- [x] Permission, revision guard and audit logging on split/unsplit actions
      (`sales.create`; `restaurant_order.bill_split`, `restaurant_order.bills_cleared`,
      `restaurant_bill.billed`; `clear-bills/` restores single-bill checkout).

### 1.3 Individual item cancellation (permission, reason, audit log)
- [x] `POST /api/v2/restaurant-orders/{id}/items/{item_id}/cancel/` with a
      mandatory reason; permission `restaurant.orders.cancel`.
- [x] Cancelling a dispatched line keeps recipe consumption (ingredients were
      used); cancelling a draft line prevents consumption.
- [x] Order totals, revision, status and linked item state are recomputed under
      a row lock; audit log records item, reason, before/after totals.
- [x] Cancelling the last active item cancels the order.
- [x] Completed retail sales are corrected through the authorised return flow
      (`SaleReturn`: request → authorise → complete) — financial records are
      never edited in place.

### 1.4 Kitchen order updates and preparation tracking (partial acknowledgement)
- [x] Per-line kitchen ready: `POST /api/v2/restaurant-orders/{id}/items/{item_id}/ready/`
      (permission `restaurant.kitchen.ready`).
- [x] Per-line service: `POST /api/v2/restaurant-orders/{id}/items/{item_id}/serve/`
      (permission `restaurant.orders.serve`).
- [x] Kitchen tickets show every active line of the current round with its own
      preparation status.
- [x] Order status is derived from line state (SENT → READY → SERVED) so the
      next workflow step unlocks as soon as the last line reaches it.
- [x] Frontend kitchen display exposes per-item ready controls.

### 1.5 Restaurant billing, receipts and payment reconciliation
- [x] Cash checkout, M-Pesa settlement through verified provider callbacks,
      till/shift linkage and idempotent checkout replay (PR #51).
- [x] Split-bill checkout, split-tender reconciliation and receipts per bill.
- [x] Receipt endpoint renders the linked sale receipt (thermal and A4).

### 1.6 Recipe ingredient consumption and inventory adjustments
- [x] Recipe consumption on dispatch, immutable `RESTAURANT_USE` movements,
      cost/recipe snapshot on lines, shortage refusal, additions (PR #54, #55).
- [x] Cancelled line after dispatch leaves stock unchanged (documented and
      tested as part of 1.3).

### 1.7 Reservations and QR ordering
- [ ] Reservation model and API (timeslot, party size, table, status,
      conflict validation, permission-gated management).
- [ ] Public table QR ordering: per-table QR token, anonymous menu view and
      order submission into the waiter queue, rate-limited and tenant-scoped.
- [ ] Frontend pages for reservations and table QR menu/ordering.

---

## Phase 2 — Supermarket workflows

- [x] Barcode scanning checkout, primary barcode lookup, receipt rendering
      (PR #23, #42).
- [ ] Product variants (size/colour/pack) with independent barcode, price and
      stock.
- [x] Weighted products (fractional quantities, price per kg) across catalogue,
      POS cart, stock movements and receipts.
- [ ] Pricing controls: price history already recorded; add bulk price updates
      and discount rules with approvals.
- [x] In-app branch-specific low-stock alerts and reorder thresholds; missing
      branch balances distinctly flagged; catalogue and alerts paginated.
- [ ] Proactive low-stock notifications (email/SMS) and branch-specific
      reorder thresholds, if required by client.
- [x] Purchase orders, suppliers, goods receiving (purchasing module).
- [x] Returns/refunds/exchanges workflow (request → authorise → complete,
      restock flag, shift cash movement).
- [ ] Discounts and loyalty integration at POS (loyalty accrual/reversal
      already implemented; discount entry and approval pending).
- [x] Cashier shifts, cash sessions, drawer movements, variance review.
- [x] X live preview and one-time immutable branch-day Z report, with CSV
      export and browser print/Save as PDF (PR #72). The Z report is an
      operational closeout, not a statutory receipt or KRA/eTIMS submission.
- [x] Shift closeout report export (PR #59).
- [ ] Receipt and barcode label printing (thermal receipts exist; label
      layouts/printing pending; USB direct printing tracked separately).
- [x] Create-only bulk product CSV import/export with dry-run, per-row
      validation, atomic commit and duplicate barcode protection.
      Existing products are never overwritten. Stock is initialized separately.

---

## Phase 3 — Payments and accounting

- [x] Cash, M-Pesa and mixed (`SPLIT`) payments with server-side ledger checks
      (PR #47, #51, split payments).
- [x] M-Pesa verification, callback idempotency (`WebhookEvent`), pending
      reconciliation, duplicate-transaction prevention, till reconciliation
      (PR #26, #28, #47).
- [x] Customer phone numbers entered only for M-Pesa are never persisted
      (`payments/privacy.py` whitelist).
- [x] Restaurant split-bill checkout tender reconciliation (Phase 1.2).
- [x] Revenue, COGS, margins, expenses, profit-and-loss, cash position reports.
- [ ] Tax reporting pack (VAT output/input summary per period, taxable sales
      by rate) and verification of Kenyan VAT/eTIMS rules against official KRA
      documentation.
- [!] Live eTIMS submission — requires KRA credentials, OSCU device/API access
      and client onboarding; OSCU adapter is intentionally out of scope until
      credentials exist (ADR-0019 local recording adapter only).

---

## Phase 4 — Security and reliability

- [x] Tenant isolation on querysets/serializers (organization-scoped mixins,
      cross-tenant IDs return 404/400), branch scoping on writes.
- [x] Permission classes fail closed; explicit `required_permissions` per
      action including restaurant roles (PR #27, #45, #50).
- [x] Refund/void/cancel/discount-style actions gated by dedicated
      permissions (`sales.refund`, `returns.request`, `returns.authorize`,
      `restaurant.orders.cancel`).
- [x] JWT rotation/blacklist, login/refresh throttles, callback secret path,
      password validators and invitation-only staff creation (PR #43; PR #44
      open review).
- [ ] Rate-limit review for new public endpoints (QR ordering) and login
      lockout telemetry.
- [ ] Concurrency/network-interruption/duplicate-request test pass across new
      restaurant features (transfers done; split bills covered for state/revision
      and idempotent bill-retry, but load/race testing still pending; line
      cancellation covered by revision-guard tests).
- [x] Audit logging on state changes with sensitive-field redaction.
- [x] API runtime dependency audit with `pip-audit` and frontend high-severity
      dependency audit with `npm audit` in CI.
- [x] Read-only `check_inventory_integrity` command verifies branch stock
      balances against movement continuity, before/delta/after equations and
      organization scope.
- [x] Inventory movements reject model and queryset updates/deletes; branch
      stock balances are read-only in Django admin.
- [x] Financial and split-bill integrity checks, PostgreSQL split-bill guards,
      append-only audit trigger and backup/restore audit validation (PR #76).
      The database owner can still bypass triggers; separate runtime and migration
      roles remain a deployment hardening opportunity.
- [x] Scheduled integrity-check wrapper with private JSONL logs (PR #76).
- [!] Configure and verify periodic integrity-check alert delivery on each client VPS.

---

## Phase 5 — Self-hosted deployment (Docker Compose on a VPS)

The repository now contains the Docker Compose self-hosted deployment path.
The checked items below mean the implementation and automated smoke coverage
exist; they do not mean the client's VPS, domain, certificates, off-host backup
destination or monitoring have been configured.

- [x] API `Dockerfile` (Gunicorn, migrations/static collection, non-root
      runtime and health check).
- [x] Frontend `Dockerfile` (Vite build served by Nginx, API/callback proxy).
- [x] `docker-compose.yml`: PostgreSQL persistent volume, API and Nginx
      services, restart policies, health checks and log rotation.
- [x] Nginx reverse proxy with HTTPS configuration, security headers, gzip,
      upload limits and proxy timeouts.
- [x] `.env.production.example` and instructions for independent production
      secrets, host configuration and provider credentials.
- [x] PostgreSQL backup and restore scripts; Compose smoke workflow creates a
      backup and restores it into an isolated empty database.
- [x] Configurable local retention, optional age encryption and rclone upload
      (off-host uploads require encryption); stubbed tooling regression tests.
- [x] Deployment migrations and documented initial operator onboarding.
- [x] Installation, upgrade, rollback, backup, restore and recovery runbook in
      `docs/SELF-HOSTED-DEPLOYMENT.md`.
- [!] Client-specific VPS provisioning, DNS, trusted TLS certificate,
      age/rclone recipient and destination setup, cron schedule/mail delivery,
      monitoring and recovery rehearsal remain external handover tasks.

---

## Phase 6 — Acceptance testing

- [ ] Full supermarket acceptance test including weighted sale, manual
      M-Pesa, mixed tender, return, inventory reconciliation and Z closeout.
- [ ] Full restaurant acceptance test including reservations/QR, kitchen
      rounds, recipe stock, transfer, cancellations, split bills and closeout.
- [x] Automated hybrid cash trading-day regression: retail sale/return,
      restaurant kitchen rounds and split bills, receipts, shift reconciliation
      and immutable Z snapshot (`test_hybrid_cash_trading_day`).
- [ ] Mobile responsiveness pass on POS, restaurant orders, kitchen display.
- [ ] Cashier terminal, kitchen display and manager report walkthroughs.
- [ ] Permission matrix verification for all seeded roles.
- [ ] Payment integrity verification against M-Pesa sandbox.
- [!] Physical hardware verification: thermal receipt printer (USB/network),
      barcode scanner, cash drawer, dedicated kitchen display.
- [!] Live M-Pesa production credentials and Daraja go-live sign-off.
- [!] Client configuration: organisation profile, branches, tills, staff
      accounts, menu/recipes, product catalogue import, tax rates and prices.
- [!] Manual UAT sign-off with the client on their devices and network.

---

## Blocked / external dependencies summary

| Item | Blocked on |
|---|---|
| Live eTIMS/OSCU submission | KRA credentials and client onboarding |
| Live M-Pesa production | Safaricom Daraja production credentials, go-live approval |
| Thermal/label printer verification | Physical printer hardware |
| Barcode scanner verification | Physical scanner hardware |
| Kitchen display verification | Physical display/tablet |
| Final acceptance | Client data, UAT sessions, sign-off |

