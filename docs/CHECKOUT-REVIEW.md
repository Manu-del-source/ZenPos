# Checkout follow-up review — 2026-11-28

## Scope and evidence

Reviewed the actual diffs of the four requested commits, against base
`847908f237ee75d0a3b9ebaee4d3587eb10423bd`:

| Commit | Actual scope |
|---|---|
| `a30810d` | Repository findings and implementation plan only. |
| `baeea53` | Catalogue barcode support, one barcode constraint migration, cash tender validation, payment safety changes, receipt details, and backend tests. |
| `9be0ec6` | Existing POS/Inventory/Orders changes, inline receipt, read-only loyalty page, test discovery, and development-only component test dependency. |
| `f5ca3bb` | Checkout operations/deployment documentation only. |

The active application remains `frontend` plus `apps/api`. This is the
`Manu-del-source/ZenPos` checkout, on `arena/00e89508-zenpos`. Nothing was pushed,
merged, deployed, or changed on main/master. No live Neon or Safaricom connection
was used in this review.

## Authentication: unchanged

Compared the base commit with both the four commits and the working tree.
There are no changes to `apps/api/config`, `apps/api/modules/accounts`,
`frontend/src/services`, `frontend/src/pages/Login.jsx`, `frontend/src/main.jsx`,
or the legacy `api`, `backend`, and `zenpos_core` implementations.

The only previous `frontend/src/App.jsx` changes are the loyalty import, menu
entry and route using the existing permission wrapper. Authentication guards,
login, registration, token refresh, logout, provider configuration and session
implementation were not edited. Existing backend authentication/RBAC tests and
frontend login/session tests run as part of the successful regression suites.
The checkout recovery draft is POS state, not an authentication session.

## Phone privacy: precise finding

There is **not** a repository-wide absence of phone contacts: the existing
Customers page/model deliberately supports explicitly entered customer phone
contacts. That pre-existing business workflow was preserved, not removed.

M-Pesa delivery numbers do not create or update Customer records. Payment
creation discards the phone after passing it to the provider, apart from the
existing provider request/callback records used for reconciliation. Payment
status serializers do not expose raw provider payloads or phone contacts.
A regression test confirms STK initiation does not create a reusable customer.

New drafts already omitted phone numbers, but the original rebuild still read
older session-storage drafts without scrubbing them. Fixed with
`frontend/src/lib/checkoutDraft.js`: only sale/payment/client references and a
start timestamp can be persisted. Reading a legacy draft rewrites it without
phone/customer fields; malformed drafts are removed. This scrub happens when
POS opens on that browser tab. Old tabs/devices not opened or upgraded cannot
be remotely scrubbed by this application change.

No live database contents, historical payment payload retention policy, or
other browsers' storage was inspected. Those are deployment/data-governance
checks, not claims established by unit tests.

## Genuine issues fixed

| Finding | Resolution / regression coverage |
|---|---|
| Reload ignored a draft containing sale ID but not payment ID. A response can be lost between those writes. | Resume the saved sale, recover its backend total and existing payment, and poll it. A completed payment is recovered too; no new STK is needed. |
| Recovery outage with no payment ID made “Check again” require another phone entry. | A check now recovers by sale ID without sending another push. |
| STK HTTP 5xx, malformed response shapes or missing request IDs could be treated as definite failure. | Ambiguous responses remain pending; only explicit refusals are considered failed. Token response parsing also fails safely. |
| Missing provider configuration could leave a PENDING payment with no attempt. | Construct/validate the provider before saving the payment. Configuration failure creates no orphan payment and releases an unpaid reservation. |
| A mismatched successful callback was failed and its stock released, permitting a new charge despite a possible debit. | Keep it pending/reserved, record the discrepancy, and flag its attempt for operational reconciliation. A bare successful query cannot bypass that flag. |
| Callback numeric edge cases could raise server errors or round a reported discrepancy away. | Reject non-finite/non-positive callback amounts and compare the exact amount. Successful callbacks require amount and receipt reference. |
| Query result could name a different CheckoutRequestID. | An explicitly mismatched reference cannot settle the payment. |
| A local void could abandon an STK that remained live on the customer's phone. | Backend refuses voiding PENDING STK payments. Provider confirmation/reconciliation must resolve them first. |
| Cash/split legs or Till matching could settle money already requested by a pending STK. | Both paths refuse alternative settlement while the STK remains pending. |
| A sale could be voided after initial serializer validation. | Recheck locked sale status before creating a payment. |
| Branch stock lookup checked postings but not branch-scoped product permission, and malformed UUIDs could produce a 500. | Use existing branch permission helper, reject inactive branches, and return a controlled not-found response for invalid identifiers. |
| POS showed void controls without refund permission; history showed return controls without return permission. | Controls now mirror existing `sales.refund` / `returns.request` permissions. Server authorization remains authoritative. |

No new payment status, manual paid override, customer profile system,
authentication implementation, or unrelated page redesign was introduced.

## Permission review

- Scanning/catalogue reads: `products.view`; branch-stock reads additionally
  enforce branch access and branch-scoped product permission.
- Sale creation and payment initiation: `sales.create`, tenant/branch scoping,
  server-stamped cashier, locked stock validation and server-calculated totals.
- Sale/payment history, status and receipt retrieval: `sales.view` with the
  existing tenant/branch restrictions.
- Voiding: `sales.refund`; returns: `returns.request`; return completion remains
  controlled by the existing return workflow.
- Product writes: existing `products.create` / `products.update`; stock changes:
  `inventory.adjust`. Cashiers do not gain management permissions.
- Loyalty balances: `customers.manage`, matching the existing API.

Navigation is only a convenience; API checks are not replaced by UI checks.

## Database / Neon migration review

There are **no additional schema migrations** in this follow-up. The shipped
`catalog.0004_productbarcode_barcode_not_blank` is unchanged. It only adds a
PostgreSQL CHECK constraint to the existing barcode table; it neither creates
customer fields nor rewrites authentication or financial data.

Verified on local PostgreSQL 17.12:

1. The migration applies to valid existing rows without changing them.
2. Reversing it removes the constraint without deleting rows.
3. Empty/whitespace legacy rows cause the forward migration to fail atomically;
   they are not silently deleted or assigned invented labels.
4. After explicitly removing the invalid test row, migration succeeds and the
   original valid barcode/product association is retained.
5. Django reports no missing migrations; generated SQL is standard PostgreSQL
   `ALTER TABLE ... ADD CONSTRAINT ... CHECK`, supported by Neon PostgreSQL.

**Not verified:** the actual Neon database version, schema history, dirty rows,
row counts, lock contention, permissions or backup/restore capability. Adding a
validated constraint scans the table and takes a table lock. Use a tested
maintenance window and lock/statement timeouts. Do not interpret local success
as permission to run migrations on Neon.

## Verification results

- Full active Django regression suite: **620 passed** (Python 3.13.7,
  PostgreSQL 17.12; provider calls mocked).
- Frontend Vitest suite: **49 passed**, including checkout, draft privacy,
  history/reprint permissions, receipt dispatch, cart, offline queue,
  routing and existing login/session tests.
- `python manage.py check`: passed.
- `python manage.py makemigrations --check --dry-run`: no changes detected.
- `ruff check .` in `apps/api`: passed.
- `npm run build`: passed; existing-size production chunk warning remains.
- `git diff --check`: passed.

The locally built Python lacks SQLite, so pytest plugin autoload was disabled
and `pytest_django.plugin` loaded explicitly; this avoids the unrelated coverage
plugin importing SQLite. No coverage measurement is claimed. Existing suite
warnings concern local missing collected static files, naive datetimes in report
tests and a deliberately short JWT key in an authentication test.

Existing dashboard/reporting, purchasing, inventory, customer, branch and staff
API regressions pass. The frontend compiles all existing routes; checkout and
history have component coverage. **An interactive browser walkthrough of every
existing management form was not performed.** Full browser, scanner and printer
acceptance remains required.

## Remaining go-live risks / decisions

1. No live Neon, Daraja sandbox/production, public HTTPS callback, USB scanner,
   browser print-dialog or QZ/thermal hardware acceptance was performed.
2. Uncertain requests with no CheckoutRequestID and flagged amount disputes
   intentionally remain pending and hold stock. An authorized, audited
   reconciliation procedure/tool must be agreed before live operation. Do not
   bypass the guard by editing payment rows or re-ringing a disputed basket.
3. The existing completed-payment refund workflow records ledger reversals;
   it does not implement a Daraja refund/reversal API. A local REFUNDED label
   must not be treated as proof that mobile money was returned.
4. Existing whole-shilling Daraja rounding is retained. The merchant must
   approve how fractional-KES sale totals are presented/settled before rollout.
5. Callback trust uses the existing secret URL plus issued request/reference
   and amount checks; Safaricom callback bodies are not cryptographically
   signed here. Keep that URL secret, use HTTPS and monitor reconciliation.
6. Real customer/contact and payment-payload retention policies need an
   operator audit; preserving existing explicit customer contacts is deliberate.

## Exact next steps — only after explicit authorization

1. Review these branch changes and authorize the desired push/PR or staging
   action. No push, merge, deployment or production migration is preauthorized.
2. Obtain a Neon restore point/backup and test recovery. Use a non-production
   copy to check actual migration history and estimate constraint lock duration.
3. In the target environment, inspect both `showmigrations` and
   `python manage.py migrate catalog 0004 --plan`. **Stop** if the plan would
   apply unrelated/unapproved authentication or provider-identity migrations
   already present in the repository. Do not blindly run all pending migrations.
4. On the authorized staging database, count invalid barcode rows:
   `SELECT count(*) FROM catalog_productbarcode WHERE barcode ~ '^[[:space:]]*$';`
   Have authorized staff correct those rows from actual labels. No SKU/name
   substitutions. Verify the actual products needed by each till have barcodes.
5. Configure API secrets outside Git/chat: SSL-required Neon `DATABASE_URL`,
   existing Django host/origin/auth settings, `MPESA_ENV`, consumer key/secret,
   shortcode, passkey, HTTPS callback base and a strong nonempty callback secret.
   Verify the callback base ends `/callbacks/mpesa/callback` and the deployed
   route receives the appended secret. Never place provider credentials in Vite.
6. With an approved migration plan, apply the catalogue constraint in staging
   using suitable lock/statement timeouts. Re-run Django checks, migration
   detection, tests and frontend build. Test rollback without discarding money
   records or silently releasing pending reservations.
7. Run Daraja acceptance: one push per sale, PIN success, cancellation,
   insufficient funds, delayed/duplicate callbacks, lost responses, refresh
   recovery, wrong amounts/references and STK Query recovery. Resolve the
   reconciliation/refund/rounding decisions above with the merchant.
8. Walk all existing pages with admin/manager/cashier/custom branch roles.
   Test scanner bursts, quantity/stock, cash/change, offline replay, history
   retrieval, 80 mm browser printing and QZ printing on actual till hardware.
9. Configure and monitor `reap_stale_mpesa`; alert on old PENDING requests and
   `reconciliation_required` attempt errors. Never auto-clear them by age.
10. Only after successful staging acceptance and a separate explicit go-live
    authorization, schedule the production migration/release and monitored pilot.
