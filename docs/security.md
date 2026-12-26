# Security posture

What is enforced where, as of phase 10. This is the honest inventory: the
controls that exist, the boundaries they hold, and the limitations that are
accepted and named (see the last section) rather than silently papered over.

## Authorization

- **Server-side only.** Every API request passes through
  `modules.accounts.permissions.HasPermission` (the project-wide default
  permission class). A view that declares no `required_permissions` still
  requires an authenticated user — forgetting a declaration fails *closed*.
  Frontend button-hiding is a courtesy, never a control.
- **Two halves, kept apart.** *What* a user may do comes from their roles
  (`resource.action` codes, seeded by migration, granted per branch or per
  tenant). *Where* they may do it comes from branch postings
  (`BranchScopedMixin`). The tenant boundary is `OrganizationScopedMixin`:
  another organization's row is a 404, never a 403 that confirms existence.
- **Branch-scoped stock authority.** A stock mutation names its branch and is
  checked against `inventory.adjust` *at that branch*, so an Inventory
  Manager granted one shop can open and correct that shop's stock without an
  organization-wide grant. Branch postings are a separate gate: a branch you
  are not posted to is refused. A branch-less (organization-wide) adjustment
  still requires an unrestricted grant and must be requested explicitly with
  `scope: "organization"`; opening stock is never organization-wide. Product
  registration with opening stock commits both rows in one transaction and is
  replay-safe by client reference. See [SCAN-TO-INVENTORY.md](SCAN-TO-INVENTORY.md).
- **Phase 9 audit:** every viewset is mixin-scoped or manually scoped with a
  named reason and a cross-tenant test (the reporting aggregates are the
  manual case). No unscoped tenant data found. The only global read is the
  permission catalogue (the vocabulary itself), and the only platform-wide
  writes are the superuser-only platform routes.

## Authentication and sessions

- JWT via simplejwt: 30-minute access tokens (env-tunable), 7-day refresh
  tokens, **rotation with blacklist-after-rotation** — a stolen refresh token
  is dead the moment it is used.
- Login and refresh are throttled (10/min, 60/min per client) on top of the
  global anon/user throttles (60/min, 1000/hour).
- Passwords must satisfy similarity, minimum length (10), common-password
  and numeric-only validators.
- A password reset (manager-for-cashier path) blacklists **all** outstanding
  refresh tokens, so a reset ends every existing session.
- Signing out blacklists the refresh token; the audit row exists either way.
- Deactivated users and users of suspended organizations are refused at
  login, at refresh and on every API call — a held token dies the moment the
  flag flips (ADR-0022).

## Secrets

- No secret is hard-coded. `DJANGO_SECRET_KEY` is required when
  `DJANGO_DEBUG` is false (the settings module refuses to boot otherwise);
  M-Pesa credentials come from the environment only and the provider adapter
  raises at construction when one is missing (ADR-0005).
- `.env` files are git-ignored (`**/.env`); the repository carries
  `.env.example` templates with placeholders only. A phase-10 scan found no
  credential patterns in committed files and no tracked `.env`.
- The KRA eTIMS device `api_key` is a credential: stored on the device row,
  admin-only (no API serializer exposes it), and redacted from stored
  payloads by any transmitting adapter.
- Audit rows never carry secrets. `snapshot()` drops sensitive field names
  (`password`, `api_key`, `secret`, `passkey`, `token`, …) unconditionally —
  an explicit field list cannot ask one back (phase 10, with tests).
  `set_password` audits *that* the password changed, never the secret or its
  hash.

## Transport and browser

Production settings (DEBUG false): HTTPS redirect behind a trusted proxy
header, HSTS with preload and subdomains, secure + httpOnly + SameSite=Lax
session/CSRF cookies, `X-Frame-Options: DENY`, `Content-Type: nosniff`.
CORS is an explicit origin allowlist (`CORS_ALLOWED_ORIGINS`);
`CORS_ALLOW_ALL_ORIGINS` is never used. `ALLOWED_HOSTS` is environment-driven
with a loopback-only default.

## M-Pesa

- Callbacks are untrusted input (ADR-0012): the endpoint is anonymous by
  necessity, authenticated by a secret path segment, rate-limited
  (120/min), and every success is validated against a known pending payment
  by correlation id **and** amount before the money is believed. A
  mismatched amount fails closed.
- No live payments are configured in any repository state; credentials are
  environment-only.
- New M-Pesa attempts retain only minimized diagnostic fields. A customer's
  spoken STK phone number is sent to Daraja transiently and is not saved in
  attempts, webhook summaries, or payment audit results. New C2B confirmation
  records retain the receipt, amount, merchant and time, not subscriber
  identity or raw callback data. Match receipts by their confirmed reference.
- This prevents new persistence; it is not a historical data-erasure operation.
  Review old payment attempts, webhook events, C2B records, audit data and
  backups with an authorized retention/redaction plan before go-live.
  Proxies and monitoring must not collect payment request bodies or secret
  callback paths.
- The application refuses to mark settled M-Pesa sales or M-Pesa returns as
  refunded without a verified reversal workflow; use an approved operational
  reconciliation procedure until that workflow is implemented.

## Offline replay

Offline-rung sales replay through the normal sales endpoint under a
`client_reference` the till generated; the idempotency key makes a double
replay return the original sale rather than paying it twice (ADR-0018).

## Dependencies

`requirements/base.txt` constrains runtime dependency versions. CI audits the
runtime requirements with `pip-audit`; frontend CI runs `npm audit` at the high
severity threshold. These checks query current public vulnerability data and
may change as advisories are published. They do not replace review of pinned
versions or a client-specific software inventory.

To run the API audit locally from `apps/api`:

```bash
pip install -r requirements/dev.txt
pip-audit --progress-spinner off -r requirements/base.txt
```

## Mobile barcode scanner

- **Pairing is not a login.** The QR code carries a single-use pairing
  token (5-minute expiry, `secrets.token_urlsafe`, atomic claim under a row
  lock, `scanner_pairing/scanner_claim` throttles). Only SHA-256 hashes of
  pairing and scanner tokens are stored (`modules/scanner/services.py`);
  audit rows record ids and outcomes, never token material.
- **The phone session is a separate, weaker credential.**
  `ScannerTokenAuthentication` authenticates the bound cashier *as* the
  `ScannerSession`, and the project-wide `HasPermission` refuses scanner
  authentication for every ordinary view, so a scanner token cannot reach
  catalogue, customer, payment, reporting or admin endpoints. Scanner views
  opt in explicitly with `IsScannerSession`.
- **Binding is re-checked on every request:** organization, branch, till,
  cashier and the OPEN cash session, plus active cashier/tenant/till/branch.
  Events are unique on `(scanner_session, client_event_id)`, expire after
  30 seconds, and are acknowledged exactly once by the owning terminal.
  Cross-tenant, cross-cashier and cross-till delivery, token replay/grinding,
  stale-event injection and ordinary-endpoint access are covered by tests in
  `modules/scanner/tests/`.
- **Revocation follows the shift:** cashier disconnect, phone disconnect,
  shift close (`branches` close view) and cashier logout
  (`accounts` logout view) all revoke the session; a new pairing for the
  same binding replaces the previous phone.
- The scanner token lives in the phone browser's `sessionStorage` (not
  `localStorage`, and never alongside cashier credentials). Theft of an
  unlocked paired phone within an open shift is the residual risk, bounded
  by the shift binding and one-tap disconnect on both ends.

## Accepted limitations

Named, with mitigations, rather than hidden:

1. **The browser keeps the refresh token in `localStorage`.** A page-level
   XSS can read it. Mitigations in place: short access tokens, refresh
   rotation with blacklist (a stolen token dies on first use), logout and
   password reset blacklisting, and no cross-origin sharing (CORS allowlist).
   Moving sessions to httpOnly cookies is an architectural change to the
   offline-capable client, not a setting; it is not done, and this document
   does not claim it is.
2. **The M-Pesa callback secret travels in the URL path.** That is the only
   channel Safaricom's callback supports; the compensating controls are the
   correlation-id and amount validation, the throttle, and the 200-without-
   side-effects answer to duplicates.
3. **The audit log is append-only but not tamper-evident.** Rows cannot be
   edited or deleted through the API, but there is no hash chain or external
   witness; an attacker with database write access could rewrite history.
   Off-host log shipping is a deployment concern (phase 12).
4. **`requirements/` targets Django ≥ 6.0 on Python ≥ 3.12, while this
   sandbox's environment runs Django 5.2.18 on Python 3.11.2** (the pin
   predates this environment). The suite is green on both; the deployment
   target must be reconciled before launch (flagged since phase 7).
