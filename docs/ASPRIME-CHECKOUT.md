# Barcode checkout implementation and operations

## Scope

This remains the existing ZenPOS React/Vite application and modular Django REST
Framework API. Navigation, branding, business domains and authentication remain
in place. No provider, middleware, login, registration, or session implementation
was migrated or replaced. The deployed client already uses Django for POS data;
no new Supabase data or authentication integration was introduced.

The supplied Next.js paths and `zidanhafiz/ZenPOS` remote do not match this
checkout. Work was performed in `Manu-del-source/ZenPos` on the Arena-mandated
`arena/00e89508-zenpos` branch, not on master/main or a newly created branch.

## Checkout

- Scan a real barcode or type it and press Enter. Exact barcode lookup only;
  product names, SKUs and IDs are not accepted as substitute barcodes.
- The terminal no longer fetches or displays catalogue suggestions/cards.
- Repeated scans increment one row; lookups are serialized. Quantity changes
  cannot exceed the stock shown by the lookup; sale creation validates stock
  again under database locks, using the existing inventory ledger.
- Barcode lookup accepts a branch and returns its available stock. Switching
  branches is disabled while the basket contains items.
- Enter with an empty scan field reviews checkout. F3 opens cash; F4 opens
  M-Pesa. F8 confirms the current payment action. Existing help lists shortcuts.
- Cash is blocked in the UI when insufficient. The API validates the optional
  `cash_received` field against its own computed total; older API consumers
  without that field remain compatible. The checkout and offline queue send it.
- A completed sale displays the persisted receipt in an inline frame, with a
  browser print button. History reprints use the same component without popups.
  Existing QZ Tray direct USB printing is retained as an additional option.
- Receipts include recorded lines, tax groups, subtotal, discount, grand total,
  cashier, receipt number, date/time and configured branch business details.
  Thermal CSS includes 80 mm page sizing. Select 80 mm/no margins in the print
  dialog. Browser dispatch is not proof that physical paper printed.
- Loyalty points navigation reads existing balances under `customers.manage`,
  the same permission the existing loyalty API requires. No new points formula.

## Barcodes and migration

The real barcode field already exists on `catalog.ProductBarcode`, with a
per-organization `(organization, barcode)` unique database constraint from
`catalog.0001_initial`. This supports multiple manufacturer/carton labels and
allows separate businesses to stock the same EAN. A redundant global-unique
column on Product was deliberately not added.

Authorized product creation/editing now accepts `barcode` as a primary-barcode
write field in the same database transaction. Reads continue returning the
existing `barcodes` list; prior labels remain valid when a new primary is added.
The inventory form separates SKU and primary barcode. The existing barcode API
continues supporting management of additional labels.

New migration: `catalog/0004_productbarcode_barcode_not_blank.py` adds the
`barcode_not_blank` database constraint. Before deploying, identify and correct
empty/whitespace barcode rows; the migration intentionally does not delete data
or invent labels. Then run from `apps/api`:

```sh
python manage.py migrate
python manage.py check
python manage.py makemigrations --check --dry-run
```

## M-Pesa safety and operational limits

- Only backend-confirmed payment status completes the checkout. An STK initiation
  response, customer SMS or customer statement is not payment proof.
- Initiation is serialized under the sale lock. Any PENDING STK payment blocks
  another push for that sale, even when older than five minutes.
- Callbacks parse Daraja's `Name` metadata keys (legacy `Key` fixtures remain
  accepted), match an issued checkout request and validate the exact amount
  recorded on its attempt. Missing success amounts are rejected, not assumed.
- Callback processing remains transactional and idempotent. STK Query is used
  by the existing aged-payment status/reconciliation path and scheduled sweep.
- Network loss after posting an STK request is treated as uncertain, not failed.
  An unreachable provider no longer fabricates a timeout failure or releases
  the reservation, which could permit a second charge for money already paid.
- Uncertain payments without a request ID require operational reconciliation
  with Safaricom. They intentionally remain pending. There is no new manual
  "customer says paid" override. Train operators not to void/re-ring uncertain
  debits merely to bypass the pending state. The backend now blocks voids,
  cash legs and Till matching while an STK request remains pending.
- Phone numbers are used for payment delivery/reconciliation only; checkout
  recovery drafts whitelist identifiers and scrub legacy phone fields on read.
  No customer/contact is created from
  the payment number. Existing explicitly selected loyalty customers remain
  separate from payment delivery data.
- Existing whole-shilling Daraja rounding remains: the attempt records the
  exact rounded provider amount and verification compares to that amount.

Schedule `python manage.py reap_stale_mpesa` using existing deployment tooling.
PENDING results during outages need monitoring and reconciliation, not retries.

## Environment

Use the existing root `.env.example`; secrets belong in API environment variables:

- `DATABASE_URL`: Neon PostgreSQL URI with `sslmode=require`;
  `POSTGRES_SSL_REQUIRE=true` for hosted deployments.
- Existing Django configuration: `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=false`,
  `DJANGO_ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS` as
  appropriate to the deployment. Preserve existing authentication configuration.
- `MPESA_ENV` (`sandbox` or `production`), `MPESA_CONSUMER_KEY`,
  `MPESA_CONSUMER_SECRET`, `MPESA_SHORTCODE`, `MPESA_PASSKEY`.
- `MPESA_CALLBACK_URL`: public HTTPS base ending `/callbacks/mpesa/callback`;
  the adapter appends `/<MPESA_CALLBACK_SECRET>/` to reach the existing route.
- `MPESA_CALLBACK_SECRET`: long random callback path secret.
- Frontend: default same-origin `/api/v2`; optional `VITE_API_BASE_URL` and
  development-only `VITE_DEV_API_TARGET`. Never put Daraja credentials in Vite.

No new runtime package was added. `react-test-renderer` is a development-only
addition for checkout and receipt component tests. Test discovery now includes
previously skipped JSX tests and the existing frontend routing/session tests.

## External acceptance still required

Live Neon connectivity, Daraja sandbox/production transactions, publicly
reachable HTTPS callbacks, actual USB scanner timing, browser printer dialogs,
QZ Tray and 80 mm printer hardware are not proven by mocked tests. Test these
before rollout. No fiscal certification or authorized tax-device integration is
claimed by this change. Existing tax/eTIMS functionality is preserved.

See `docs/CHECKOUT-REVIEW.md` for the follow-up audit, regression results,
migration safety checks and authorization-gated deployment checklist.
