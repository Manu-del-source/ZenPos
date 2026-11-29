# Barcode checkout rebuild

## Inspection and scope

The active application is `frontend` (React/Vite) and `apps/api` (Django/DRF).
The requested `app/cashier`, `actions` and TypeScript stores do not exist here.
Root `api`, `backend`, and `apps/web` are legacy, not deployment targets.
The checkout already has payment, stock reservation, offline queue, tax,
receipt, and permission-aware navigation infrastructure; preserve these.
No authentication, login, provider, session middleware, or RBAC changes planned.
The checked-out repository remote is Manu-del-source/ZenPos, not zidanhafiz/ZenPOS.
The Arena session branch is fixed to arena/00e89508-zenpos.

## Implementation sequence

1. Reuse existing Django/DRF and DATABASE_URL configuration (Neon supports this
   already; use an sslmode=require connection string).
2. Keep ProductBarcode's real barcode field and per-organization unique database
   constraint rather than duplicating identifiers on Product. Remove SKU lookup
   fallback, reject archived/inactive products, and expose branch availability.
3. Remove active catalogue fetching and suggestions from the cashier terminal;
   scan exact barcodes only, serialize scans, and validate cart quantities.
4. Show the persisted 80mm receipt inline after payment; reuse the same receipt
   for browser printing without popups, including history reprints. Preserve QZ.
5. Preserve cash/offline workflows and add server-side tender validation for
   clients supplying cash_received (older integrations remain compatible).
6. Harden payment verification: missing callback amount is not payment proof;
   provider unavailability must not authorize a duplicate charge. Do not persist
   phone numbers in browser recovery drafts or reusable customer contacts.
7. Run existing and new frontend/backend tests, build, lint, Django checks and
   migration detection; report infrastructure/credential limitations explicitly.

## External validation

Daraja credentials, publicly reachable HTTPS callbacks, Neon connection, actual
USB scanners and 80mm printer hardware are required for end-to-end acceptance.
Receipts are not a fiscal compliance claim.
