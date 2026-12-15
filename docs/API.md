# ZenPOS API

Versioned REST API served by the Django service. The authoritative
description of every endpoint is the code: each module registers its router
in `modules/<module>/urls.py`, mounted under the shared `/api/v2/` prefix in
`apps/api/config/urls.py`. This document is the reading guide —
conventions, authentication and the route map — not a second registry that
can drift.

## Conventions

- **Base URL:** `/api/v2/`. All paths below are relative to it.
- **Auth:** JWT bearer tokens. `POST auth/login/` returns `access`
  (short-lived, default 30 min) and `refresh` (default 7 days, rotated and
  blacklisted on every use; `POST auth/refresh/` exchanges it).
  `POST auth/logout/` blacklists the presented refresh token.
  `GET auth/me/` returns the caller's identity, organization, roles and
  permission codes.
- **Authorization:** server-side, fail-closed. Every viewset declares the
  permission code(s) it enforces (the default permission class requires
  both an authenticated user and the code). The tenant boundary is
  enforced by scoping mixins; cross-tenant access returns 404,
  insufficient permission returns 403.
- **Pagination:** list endpoints return
  `{"count": n, "results": [...]}` (page/page_size query params).
- **Money and quantities:** Decimal everywhere in the wire format
  (serialized as strings); never floats.
- **Errors:** DRF shapes — `{"detail": "..."}` for a single message,
  `{"field": ["message"]}` for field-level validation.
- **Idempotency:** `POST sales/` accepts a `client_reference`; two requests
  with the same value produce one sale (the replayed one answers 200).
  This is what the offline queue relies on (Phase 5).
- **Audit:** consequential actions (login, logout, payment completion,
  voids, stock counts, organization lifecycle, …) write an append-only
  audit row with actor, IP and a before/after snapshot. Snapshots drop
  sensitive field names unconditionally (ADR-0023).

## Route map

**Identity & administration** (`accounts`)
`roles/`, `permissions/`, `users/` (+ `set-branch-access/`,
`set-password/`, `set-roles/`), `employees/`, `audit-logs/`,
`auth/login/`, `auth/refresh/`, `auth/logout/`, `auth/me/`

**Workspace** (`organizations`, `branches`)
`organizations/` (read own org; superusers see all; profile edit with
`settings.manage`), `branches/`, `tills/`, `cash-sessions/`
(open/close with a counted opening and closing float — Phase 1),
`business-units/` (branch-level departments, tenant-scoped; create/update
with `settings.manage`). Organizations choose `RETAIL`, `RESTAURANT` or
`HYBRID` during platform onboarding.

**Catalogue** (`catalog`)
`products/` (`?search=` matches name/SKU/barcode; delete archives),
`product-barcodes/`, `categories/`, `brands/`, `units/`, `tax-rates/`,
`price-history/`

**Inventory** (`inventory`)
`adjustments/`, `inventory-movements/` (append-only ledger; accepts `?business_unit=`),
`stock-counts/` (POST `{branch, counts: [{product, counted_quantity}],
notes}` posts the correcting movements; create/list/retrieve only),
`transfers/` (branch-tobranch movement, two-sided)

**Purchasing** (`purchasing`)
`suppliers/`, `purchase-orders/` (approve/receive workflow),
`goods-receipts/`

**Sales** (`sales`, `payments`)
`sales/` (+ `receipt/`, `returns/`, `void/`; accepts `?business_unit=`), `sales/reports/`,
`returns/` (+ `authorize/`, `cancel/`, `complete/`, `reject/`),
`payments/` (read-only ledger; writes happen in the payment flow)

**Cash & expenses** (`expenses`)
`expense-categories/`, `expenses/` (+ `POST expenses/{id}/reverse/` —
a reversing entry, never a rewrite)

**Customers & loyalty** (`customers`, `loyalty`)
`customers/` (archive, never delete), `loyalty-rules/` (one per
organization: KES amount → points), `loyalty-accounts/` (ledger-gated
balances)

**eTIMS** (`etims`)
`etims/invoices/` — read-only ledger of the compliance documents the
domain writes (issuance on sale, cancellation on void). There is
deliberately no client path that creates or edits a document (ADR-0019,
ADR-0024).

**Reporting** (`reporting`)
`analytics/` — `daily-sales-trend/`, `stock-value/`, `low-stock/`,
`inventory-status/`, `purchasing/`, `inventory-movements/` (department filter via `?business_unit=`),
`transfers/`, `returns/`, `loyalty/`, `branch-performance/`;
`finance/` — `profit-and-loss/`, `cash-position/`,
`product-margins/`. All read-only, `reports.view`-gated and scoped to
the caller's tenant and branches (permission and scoping are both
required — ADR history in `reporting/views.py`).

**Platform operators** (superuser-only, `organizations`)
`platform/organizations/` (POST: onboard a tenant — organization + first
branch + first admin in one audited transaction),
`platform/organizations/{id}/suspend/` and `…/activate/`. The lifecycle
switch is enforced at login, token refresh and every API call
(ADR-0022).

## Provider callbacks (outside `/api/v2/`)

- `POST /callbacks/mpesa/callback/<secret>/` — Safaricom STK push
  callback. Anonymous by design: the URL path secret is the
  authentication (Safaricom supports no header auth), correlation ID and
  amount are validated against the known attempt, and the endpoint is
  throttled (ADR-0012). See `modules/payments/mpesa_urls.py`.

## Data model

[`database/schema.md`](database/schema.md) documents the tables, the
append-only invariants and the tenant/branch scoping columns.

## Restaurant orders (phase 15)

`POST restaurant-orders/` creates a dine-in or takeaway order using the shared
catalogue. The payload includes a retry-safe `client_reference`, `branch`, an active restaurant/cafe
`business_unit`, `order_type`, and `items` (`product`, `quantity`, optional
`notes`). Dine-in requires `table_reference`; takeaway rejects it. Prices and
tax are snapshotted from the product catalogue by the server. The endpoint
never deducts stock or records a payment.

`GET restaurant-orders/` supports `?status=` and `?business_unit=` filters;
retrieve uses the order UUID. Lifecycle actions are `POST
restaurant-orders/{id}/send/`, `/ready/`, `/serve/`, and `/cancel/`.
Transitions are validated and audited. Orders are tenant- and branch-scoped
and only available for Restaurant or Hybrid businesses.

**Restaurant permissions and staff workspaces**

- `restaurant.orders.view`: list/retrieve orders with totals.
- `restaurant.orders.create`: create and send orders; order creation and send
  also require view access. `GET restaurant-orders/menu/?branch=<uuid>&search=`
  returns a paginated active shared catalogue (ID, name, SKU and price only).
- `restaurant.orders.serve` / `restaurant.orders.cancel`: serve / cancel orders;
  both require view access in the same branch.
- `restaurant.kitchen.view`: `GET restaurant-orders/kitchen/?business_unit=<uuid>`
  returns active sent and ready tickets with names, quantities and preparation
  notes, without financial totals.
- `restaurant.kitchen.ready`: mark ready (requires kitchen view in the same branch).

System roles: WAITER (create/send/serve), KITCHEN_STAFF (prepare/ready),
CASHIER (order read and checkout when also granted sales.create and sales.view);
ADMIN/MANAGER/SUPERVISOR have the restaurant operations permissions.
Custom roles must explicitly receive the new permissions.
HR can assign the new system roles to Restaurant/Hybrid tenants. The auth
profile exposes the tenant business type; sign out/in to refresh stored profiles
after upgrading. The order and kitchen screens poll the API every 10 seconds.

**Restaurant checkout**

`POST restaurant-orders/{id}/checkout/` accepts only a served order and
requires restaurant order view, sales.create and sales.view at its branch.
Supply `payment_method` (CASH or MPESA), `till` (the caller's active till with
their own open cash session), and `cash_received` for cash. The server uses
the order's stored price, tax, product and quantity; the normal sale ledger
records stock and shift cash. A successful first request returns 201; retries
with the same method return the existing linked order/sale (200). The link
is unique. A voided bill remains linked and requires supervisor review.

MPESA creates an unpaid sale with its stock reservation; send the STK prompt
through `POST payments/` with the linked sale ID, method and transient phone.
Use `GET payments/{id}/` for provider status reconciliation. Only confirmed
completed payments settle the bill. Whole-shilling totals only (Daraja
rounds the requested amount); no split payment, cash fallback or direct till
receipt matching on restaurant bills in this phase. Do not retry a reported
debit without verification. Order reads return `billing.status` for the
waiter; sale number/ID, method and pending payment ID require sales.view at
the order branch. Only paid bills offer receipts in the restaurant workspace.

Table references remain text (not a managed floor plan), menu items come from
the shared catalogue, and recipes, QR orders and reservations remain separate
development. Creating or serving an order does not record a payment or deduct
inventory. Checkout is online only.


