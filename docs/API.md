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
`adjustments/` (POST `{product, branch, quantity, type, notes}` is a
branch-scoped adjustment authorized at that branch; omit `branch` only with
`scope: "organization"`, which needs an unrestricted `inventory.adjust`
grant), `opening-stock/` (POST `{product, branch, quantity, reason,
reference}` opens a product's first balance at one branch; replaying
`reference` returns the same movement), `inventory-movements/` (append-only
ledger; accepts `?business_unit=`), `stock-counts/` (POST `{branch,
counts: [{product, counted_quantity}], notes}` posts the correcting
movements; create/list/retrieve only), `transfers/` (branch-to-branch
movement, two-sided). `products/` also accepts `opening_stock`,
`opening_stock_branch`, `opening_stock_reason` and `opening_stock_reference`
on create, so registration and opening stock commit together. See
[SCAN-TO-INVENTORY.md](SCAN-TO-INVENTORY.md).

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

**Mobile barcode scanner** (`scanner`)
`scanner/pairings/` (cashier JWT + `sales.create`: mint a single-use,
five-minute pairing token for the caller's open shift at one till),
`scanner/pairings/claim/` (phone: exchange the pairing token once for a
dedicated scanner-session token), `scanner/session/` (+ `heartbeat/`,
`disconnect/`), `scanner/events/` (phone submits one barcode with a
client-generated `client_event_id`; idempotent per session),
`scanner/events/{id}/` (phone polls the terminal's acknowledgement),
`scanner/events/pending/?till=&cash_session=` and
`scanner/events/{id}/ack/` (terminal, JWT: pending scans for its binding
and the one-time `ADDED`/`NOT_FOUND`/`REJECTED` acknowledgement),
`scanner/sessions/` (+ revoke, terminal). Scanner-token authentication is
refused by the ordinary permission class, so a phone token reaches no
endpoint outside this group. See `docs/MOBILE-SCANNER.md`.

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

`POST restaurant-orders/` creates a dine-in or takeaway order from the selected
department’s explicitly enabled menu. The payload includes a retry-safe `client_reference`, `branch`, an active restaurant/cafe
`business_unit`, `order_type`, and `items` (`product`, `quantity`, optional
`notes`). Dine-in requires an active available `table` UUID (or an existing managed `table_reference` label for older clients); takeaway rejects a table. The server snapshots the table name. Prices and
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
  also require view access. `GET restaurant-orders/menu/?branch=<uuid>&business_unit=<uuid>&search=`
  returns only explicitly enabled active menu items (ID, name, SKU, price and section).
- `restaurant.orders.serve` / `restaurant.orders.cancel`: serve / cancel orders;
  both require view access in the same branch.
- `restaurant.kitchen.view`: `GET restaurant-orders/kitchen/?business_unit=<uuid>`
  returns active sent and ready tickets with names, quantities and preparation
  notes, without financial totals.
- `restaurant.kitchen.ready`: mark ready (requires kitchen view in the same branch).
- `restaurant.setup.manage`: add/edit restaurant tables and menu entries (ADMIN/MANAGER; custom roles must receive this permission and restaurant order view for table reads).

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
Supply `payment_method` (CASH, MPESA or SPLIT), `till` (the caller's active till
with their own open cash session), `revision` (the order revision observed by
the client) and `cash_received` for cash. The server uses the order's stored
price, tax, product and quantity; the normal sale ledger records stock and
shift cash. A successful first request returns 201; retries with the same
method return the existing linked order/sale (200). The link is unique. A
voided bill remains linked and requires supervisor review.

MPESA creates an unpaid sale with its stock reservation; send the STK prompt
through `POST payments/` with the linked sale ID, method and transient phone.
Use `GET payments/{id}/` for provider status reconciliation. Only confirmed
completed payments settle the bill. Whole-shilling totals only (Daraja
rounds the requested amount). `SPLIT` creates an unpaid sale whose legs are
recorded through `POST payments/`: each CASH leg takes an explicit `amount`
(omit it for the whole outstanding balance) and at most one MPESA leg is
charged the remaining balance (which must be whole shillings). Do not retry a
reported debit without verification. Order reads return `billing.status` for
the waiter; sale number/ID, method and pending payment ID require sales.view
at the order branch. Only paid bills offer receipts.

**Restaurant split bills**

A served order can be split before any bill exists:

- `POST restaurant-orders/{id}/split-bills/` (`revision` required; permission
  `restaurant.orders.view` + `sales.create`). Either `mode=ITEMS` with
  `bills: [{customer_name, lines: [{item: <order item id>, quantity}]}]`
  allocating every active unit exactly once, or `mode=EVEN` with `count`
  (2–20) spreading each line round-robin. Shares are computed in whole cents
  (largest remainder) so bills sum to the order total. Returns the order with
  `billing: {status, split: true, bills: [...]}`; audit
  `restaurant_order.bill_split`.
- `POST restaurant-orders/{id}/bills/{bill_id}/checkout/` creates one sale
  per bill (same body and rules as order checkout, `revision` required;
  idempotent 200 replay for the same method; audit `restaurant_bill.billed`).
  The order stays `SERVED` with `order.sale` unset; each bill carries
  `billing: {status, sale_id, sale_number, payment_method, pending_payment_id}`.
- `POST restaurant-orders/{id}/clear-bills/` (`revision` required) removes the
  bills while none has a non-voided sale, restoring single-bill checkout
  (audit `restaurant_order.bills_cleared`).

Order `billing.status` aggregates the bills: `UNBILLED` (none billed), `PAID`
(every bill paid), `PENDING`/`FAILED` (any bill in that state), `VOIDED` (all
voided) or `PARTIAL` otherwise. A split order refuses add-items, line
cancellation, table transfer, order cancellation and order-level checkout
until cleared; an occupied table is released only when every bill's sale is
fully paid. Users without `sales.view` at the order branch receive only
`billing: {status, split: true}` for a split order.

**Restaurant tables and menu setup**

`GET restaurant-tables/?business_unit=<uuid>` returns tables with capacity,
active and occupied state. Requires restaurant.orders.view. Management uses
`POST restaurant-tables/` with department, name and capacity (1–200 seats)
and `PATCH restaurant-tables/{id}/`. Names are unique case-insensitively within
each department. An occupied table cannot be renamed or disabled. Orders
hold a table through preparation and service until fully paid, cancelled,
or deliberately voided. A pending or failed M-Pesa payment does not free it.
One new dine-in order per occupied table is enforced under a department lock.
Existing text table references are migrated into managed tables; unknown
capacity stays empty and any historical overlapping orders are preserved.

`GET/POST restaurant-menu/` and `PATCH restaurant-menu/{id}/` require
restaurant.setup.manage. Add an existing active catalogue product to an
individual restaurant/cafe department with a menu section and is_active flag.
Prices, tax and inventory remain in the shared catalogue. Unassigned or
disabled products are rejected when creating new restaurant orders; older
saved orders and exact retries can still complete. No products are
automatically assigned on upgrade: managers must explicitly configure their
restaurant menus. Supermarket checkout is unchanged and uses the existing
catalogue.

Recipes, QR orders, reservations, floor plan positioning, adding to open
tables and multi-table bills remain separate development. Checkout is
online only.



