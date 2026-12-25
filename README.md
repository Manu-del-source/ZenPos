# ZenPOS

A multi-branch point-of-sale platform for Kenyan retail: sales and till
sessions, M-Pesa payments, branch inventory with an append-only movement
ledger, purchasing, customers and loyalty, KRA eTIMS document recording,
branch-level reporting, and a platform-operator surface for running the
system as a multi-tenant service.

## Stack

- **API:** Python 3.12 / Django 6 / Django REST Framework / PostgreSQL —
  `apps/api`. Authorization is server-side and fail-closed; the tenant
  boundary is a scoping mixin with cross-tenant tests; money is Decimal
  end to end.
- **Frontend:** React 18 / Vite / Tailwind — `frontend`. Permission-aware
  navigation, offline sale queue with idempotent replay, and a paired-phone
  barcode scanner page at `/scanner`.
- **Deployment:** Client-owned VPS with Docker Compose, Nginx and PostgreSQL. See the self-hosted installation below. Render/Vercel remain an alternative deployment path.

## Repository layout

```
apps/api/          Django project (config/, modules/<domain>/, scripts/)
frontend/          React SPA (src/pages/, src/services/, src/lib/)
docs/
  DEPLOYMENT.md    production deployment guide (the real stack)
  API.md           API conventions and route map
  security.md      every security control, with its location
  database/schema.md
  architecture/    overview and the ADR log (decisions.md)
```

Root-level files such as `mock-api.js`, `realtime.js`, `screens.py` and the
`apps/web` directory belong to a retired legacy stack. They are not part of
the build, the API or the deployment, and are kept only as history.

## Self-hosted VPS installation

The following is the client-owned production deployment path. It requires no Vercel, Render or Neon account. Read the [complete deployment and recovery runbook](docs/SELF-HOSTED-DEPLOYMENT.md) before installing. Example hostnames, paths and credentials must be replaced with client-approved values.


This is the Docker Compose path for a client-owned server; it does not use
Vercel, Render or Neon. Only Nginx publishes ports. PostgreSQL persists in the
`pgdata` named volume, and Django listens only inside Docker. One API process
with four threads is deliberate: Django's default rate-limit cache is local to
one process. Do not replicate the API without a shared throttle/cache design.

### Before installation

- Obtain the client's VPS console, SSH access (key-based, restricted to the
  operator), a domain or dedicated subdomain pointing to the VPS, and a trusted
  TLS certificate for that exact hostname. Start with 2 vCPU, 4 GB RAM and at
  least 40 GB SSD for a small installation; measure concurrent tills and disk
  usage before increasing load. This sizing is a starting estimate, not a
  performance guarantee. Use a supported Linux OS with Docker Engine, the
  Compose v2 plugin, Git, Bash, OpenSSL and curl installed.
- Open TCP 80 and 443 in the cloud firewall. Restrict SSH to authorized sources;
  do not publish 5432 or 8000. Avoid exposing the Docker socket or Docker API.
- Select the reviewed, green commit to install. Keep the source checkout and
  deployment credentials restricted to the operator. Give the customer web
  accounts, not GitHub, Docker or server credentials for normal use.
- Obtain client-approved privacy operator/contact, verified SMTP sender and
  credentials, branch/till details, staff emails, catalogue and menu. Do not
  enable live M-Pesa or represent local eTIMS records as accepted KRA invoices
  before provider onboarding and acceptance testing.

### First install

Clone the approved revision onto the VPS (use a read-only deploy key for a
private repository), then run from its root:

```bash
umask 077
cp .env.production.example .env.production
chmod 600 .env.production
openssl rand -hex 32  # use the output as POSTGRES_PASSWORD
openssl rand -hex 48  # separate output as DJANGO_SECRET_KEY
openssl rand -hex 48  # separate output as JWT_SIGNING_KEY
openssl rand -hex 48  # separate output as POSTGRES_RUNTIME_PASSWORD
openssl rand -hex 32  # separate MPESA_CALLBACK_SECRET, when enabled
openssl rand -hex 32  # separate MPESA_C2B_CALLBACK_SECRET, when enabled
```

Edit `.env.production` with those independent values and a real `ZENPOS_HOST`
(hostname only; e.g. `pos.client.example`). Never copy credentials into the
frontend or pass them on command lines. Compose explicitly derives the
frontend URL, allowed host, trusted origins and internal DB host from this
configuration. Only `VITE_*` build args and the optional public Google OAuth
client ID enter the frontend build. Use real privacy-contact values, not
placeholders. Set verified SMTP settings and sender before onboarding staff.

Provision a certificate using the VPS/domain owner's certificate automation,
for example Certbot with DNS validation or standalone HTTP validation before
starting Nginx. Copy the full chain and private key into the directory specified
by `ZENPOS_TLS_DIR`; use actual files, not Certbot symlinks to inaccessible
paths. Restrict access to the key and its directory. A self-signed certificate
is only for isolated test environments, never real cashier browsers. Arrange an
automatic renewal hook to replace both files and run
`docker compose --env-file .env.production exec -T web nginx -s reload`.
Verify the certificate expiry periodically. HTTP standalone renewal needs
port 80 temporarily available; plan a maintenance window or use DNS validation.

```bash
docker compose --env-file .env.production config --quiet
docker compose --env-file .env.production up -d --build --wait --wait-timeout 300
docker compose --env-file .env.production ps
curl --fail https://pos.client.example/healthz/
docker compose --env-file .env.production exec -it api python manage.py bootstrap_superuser
```

Replace the example hostname. The migration job runs before the API starts.
The API collects static files at startup. Neither step inserts demo data
or creates a default password. Run `bootstrap_superuser` once, after the initial deployment is
healthy (the `curl` check above succeeds). It is for a fresh client
installation only: the command prompts interactively for the platform
administrator's username, email and password (validated by Django's password
rules), creates a single superuser with no organisation, and refuses to run
again if a superuser already exists — so it never creates or resets platform
administrators on later runs. Use Compose up for migrations. Restarting the API alone
does not run migrations or change platform administrators.
Store the platform administrator credentials in a password manager. Log into
the SPA with that operator and use `/super-admin` to onboard the business as
HYBRID and invite its owner (platform onboarding sends the existing password
setup invitation email). Test delivery of that email. The owner configures
branches, retail and restaurant departments, tills, staff roles, tax, menu and
stock. Assign branch access and least privilege, and verify a cashier cannot
open management reports. Do not share the platform administrator credentials
with cashier staff. Confirm opening quantities and prices before trading. Use
the existing product CSV dry-run before import.

### Backups and recovery (required before live use)

```bash
bash scripts/backup.sh
```

The script uses `pg_dump` custom format and validates the archive with
`pg_restore --list` before publishing a private file in `backups/`. It refuses
to publish an archive unless both the `core_auditlog` table and its data entry
are present. Local retention defaults to 14 days. `BACKUP_RETENTION_DAYS` makes
local retention configurable, and `BACKUP_DIR` selects another private local
directory. Install
the open source `age` utility to encrypt before publish and `rclone` to upload
encrypted archives off-host:

```bash
BACKUP_RETENTION_DAYS=30 \
BACKUP_AGE_RECIPIENT='age1client-approved-public-recipient' \
BACKUP_RCLONE_DESTINATION='client-remote:zenpos-backups' \
bash scripts/backup.sh
```

When an off-host destination is set, encryption is required and the upload must
succeed for the command to return success. A failed upload leaves the validated
encrypted local archive in place and returns an error so the scheduler can
alert the operator. Configure `rclone` for the same restricted service account
that runs the job; protect its config file as a credential. The recipient is a
public encryption key. Keep the matching private age identity separately in
the client's password manager or recovery store, never on the VPS. Remote
retention belongs to the chosen storage destination and is not deleted by this
script.

Schedule the job daily (replace `/opt/zenpos` and the values with the client's
approved paths and keys). Configure local cron mail delivery before relying on
`MAILTO` for failure alerts:

```cron
MAILTO=ops@client.example
BACKUP_RETENTION_DAYS=30
BACKUP_AGE_RECIPIENT=age1client-approved-public-recipient
BACKUP_RCLONE_DESTINATION=client-remote:zenpos-backups
15 2 * * * cd /opt/zenpos && /bin/bash scripts/backup.sh
```

The cron user must have authorized Docker access, an age recipient, and the
restricted rclone configuration. Confirm the cron host can deliver mail or
connect a client-approved alerting hook; otherwise cron failures will not
notify an operator. Monitor backup size and free disk space. A local archive
alone does not protect against VPS loss. Securely back up the
.env.production file separately, along with the matching release commit and
certificate recovery instructions. Never publish either backups or secrets.

**Restore rehearsals** must run on a separate clean test installation with
trusted operator access, copied configuration and a new PostgreSQL volume.
Prefer a sanitized/synthetic archive; a production archive contains sensitive
business and personal data and must only be used with explicit authorization,
encryption, restricted access and a documented cleanup. Start only the test DB,
then restore:

```bash
docker compose --env-file .env.production up -d --wait db
bash scripts/restore.sh /absolute/path/to/backup.dump --confirm-empty-database
# Start services only after the restore command reports verification passed.
docker compose --env-file .env.production up -d --build --wait --wait-timeout 300
```

For an encrypted archive, install `age` and pass the separately stored
identity-file path only for the restore command:

```bash
BACKUP_AGE_IDENTITY=/secure/recovery/zenpos-age-identity.txt \
  bash scripts/restore.sh /absolute/path/to/backup.dump.age --confirm-empty-database
```

The script decrypts to a pipe and does not write a plaintext dump to disk. It
refuses a database containing user relations or a running API/web, checks that
the archive includes audit rows, restores in one transaction, builds/runs the
current API image once to apply pending migrations, and runs both read-only
financial and split-bill checks. It returns nonzero if either check fails and
prints each sanitized JSON report. No financial row is repaired, reconciled,
refunded or reversed automatically. If verification fails, keep the restored
installation out of service, preserve the reports, and investigate before
opening the tills.

The restore does not drop tables or volumes. Reconcile order counts, sales,
stock, receipts and login against the backup timestamp. On real recovery,
choose the correct release for the backup, preserve the damaged installation
and switch DNS only after verification. Do not run `docker compose down -v`,
volume prune, or delete the database volume in a production checkout. Rehearse
quarterly and after material schema/release changes; record the archive and
release, restore duration, verification results and any recovery gaps. The
smoke workflow uses `down -v` exclusively for its disposable synthetic test
database.

### Audit log security boundary

On PostgreSQL, migration `core.0003` installs a row trigger that rejects every
`UPDATE` and `DELETE` on `core_auditlog`; `INSERT` remains allowed. The runtime
database role must not own this table and must not receive `TRUNCATE` privileges;
run schema migrations with a separate owner/migration role. `record_audit`
continues to write inside the business transaction, so an audit insert failure
rolls back the change it records. Django admin and API access remain read-only.
Audit-referenced users and branches are protected from hard deletion rather
than being nulled out by a foreign-key cleanup; deactivate or retire them
instead.

Production Compose runs migrations and provisions grants in the one-shot
`migrate` service. The API connects as `zenpos_runtime` with only SELECT and
INSERT on the audit log. Host administrators and the database owner retain
control. Keep their credentials, backups and Docker access restricted.

Before upgrading, back up the database, add both new secrets above and run
the full Compose stack with `up -d --build`. Rebuild the API and frontend
together. The signing key change requires staff to sign in again. Custom
production deployments also need JWT_SIGNING_KEY and must configure a
separate migration role themselves.

C2B callbacks queue unverified receipts. A reviewer with sales.create and
cash.review at the sale branch must independently verify the receipt number,
till and amount on the merchant statement before confirming Match Till
Payment. This is human verification. It does not authenticate the callback
with a provider signature. Reset emails are capped at five sends per address
per local day, including accounts sharing an address.

Routine migrations and maintenance must not update or delete audit rows. An
exceptional, explicitly approved migration that must change historical rows
requires a backup, a reviewed maintenance window and an atomic migration that
disables and re-enables only this trigger in the same transaction. Verify the
trigger is enabled and run both integrity checks before reopening service.
Never leave the trigger disabled or use it as a routine cleanup mechanism.

### Updates and rollback

Do not deploy automatically from every commit. Arrange a quiet maintenance
window, end active shifts safely and check pending payments. Record the
currently deployed commit. Stop the web and API, take a complete backup and
copy it off-host, then check out the reviewed release and rebuild:

```bash
docker compose --env-file .env.production stop web api
bash scripts/backup.sh
# git checkout <reviewed-commit>
docker compose --env-file .env.production up -d --build --wait --wait-timeout 300
```

Verify HTTPS, health, login, cashier and restaurant flow before reopening tills.
If an upgrade fails, keep the site closed and preserve logs and database. If no
migration or business write occurred, the previous image/revision may be
restarted. Otherwise restore the pre-upgrade backup into a new installation on
the previous release, verify, and switch traffic. Do not blindly downgrade a
migrated database or erase newer transactions. Database dumps are sensitive.

### Operations and delivery gates

```bash
docker compose --env-file .env.production ps
docker compose --env-file .env.production logs --tail 100 api web
```

Restrict logs to authorized operators and redact identifiers, callback paths
and credentials before sharing. The proxy disables callback access logging;
application and provider logs still require review. Use an external HTTPS
health monitor and disk-space/backup-failure alerts. Review pending payment
reconciliation and expiry on a documented schedule using the existing payment
runbook. For outages, pause sales or follow the approved offline/recovery
process; do not manually mark an unverified M-Pesa transaction as paid.

Schedule the read-only inventory ledger check daily after trading closes, and
alert on a nonzero exit:

```bash
docker compose --env-file .env.production exec -T api \
  python manage.py check_inventory_integrity
```

The command checks branch stock against movement-chain equations, balances and
organization scope. Some balances predate the movement ledger, so it uses the
first recorded movement's before-balance as the opening baseline and leaves
balances with no movements untouched. It does not change stock or repair
discrepancies. Investigate and correct an issue through an authorized stock
count or reversing movement, then retain the command output with the incident
record.

#### Scheduled financial and split-bill checks

Each client installation has its own database; schedule the bundled read-only
checker for that installation only. It runs both checks in one repeatable-read,
read-only snapshot. The host `flock` prevents duplicate cron processes, while a
transaction-scoped PostgreSQL advisory lock also serializes manual and scheduled
ZenPOS checker commands against the same database. The checks perform no
provider calls, reconciliation or automatic repairs.

Create private lock/log locations for the service account (replace `zenpos`
with the account that has authorized Docker access):

```bash
sudo install -d -o zenpos -g zenpos -m 0700 /var/lock/zenpos /var/log/zenpos
sudo install -o zenpos -g zenpos -m 0600 /dev/null /var/log/zenpos/integrity.jsonl
```

Example per-installation crontab, after confirming cron mail or the client's
alerting integration works:

```cron
SHELL=/bin/bash
MAILTO=ops@client.example
ZENPOS_INTEGRITY_LOCK_FILE=/var/lock/zenpos/integrity.lock
ZENPOS_INTEGRITY_LOG_FILE=/var/log/zenpos/integrity.jsonl
30 3 * * * umask 077; /opt/zenpos/scripts/check-integrity.sh
```

When a log path is configured, the wrapper writes one JSON object per run as
JSON Lines (timestamp, exit status, and the nested checker report) with mode
`0600`. Python 3 is required for this structured log. If the command returns
success without a valid JSON report, the wrapper fails closed. Clean runs are
quiet to cron, while findings and execution failures emit output for
`MAILTO`/monitoring. Keep the log directory private, rotate logs under the same
restricted ownership and retain reports according to the client's incident
policy. Exit status `0` means no ERROR/CRITICAL findings (warnings remain in
the report); `1` means integrity findings; `2` means configuration, scope, or
missing/invalid report failure; `3` means an overlapping run was skipped.
Docker/host failures may propagate their own nonzero status. Alert on every
nonzero result, including skipped runs and missing reports. Test mail or alert
delivery rather than assuming it works.

On alert, preserve the report and deployed release/time, restrict access, and
investigate the identified internal row IDs against the source ledgers and
merchant statements. A completed M-Pesa refund is reported as a WARNING when the
local system has no provider reversal record; this is an evidence gap, not proof
that the refund failed. An authorized reviewer must compare the refund amount,
transaction date, recipient and available provider reference with the relevant
Safaricom/M-Pesa merchant statement or provider portal. Record the reviewer,
review date, statement period, matching statement entry/reference and outcome in
the client's restricted financial reconciliation/incident records, and retain
the supporting statement securely under the client's retention policy. Escalate
unmatched or ambiguous entries; do not change historical return/payment rows or
mark the warning as provider-verified merely to silence the checker. Rerun the
checker after investigation; the warning remains until an authoritative provider
reversal record is integrated. Use `--organization`, `--branch`, `--from-date` and
`--to-date` for a read-only narrowed rerun where useful. Do not edit payment,
sale, refund or stock rows to make the check pass; do not retry, refund or
reverse M-Pesa money based only on this report. Use the existing provider
verification/reconciliation workflow and an authorized maker-checker process,
then record the resolution and rerun both checks. Escalate unresolved or
potentially duplicated receipts before reusing a reference.

Before handing over a live shop:

- Rehearse install and restore on a separate test instance using synthetic data.
- On site: barcode scanner, thermal receipt print via browser, cash drawer,
  cashier keyboard, tablet/kitchen screen, internet outage and reconnection.
- Check opening stock, retail cash sale and return, shift closeout, restaurant
  order/round/ready/serve/transfer/split/payment receipt, branch-scoped reports.
- Verify SMTP invitations and reset, role assignments and privacy notice.
- Verify live payment approval and reconciliation with the client if using
  M-Pesa; verify required eTIMS integration with the client before invoicing.
- Record client acceptance and which optional functions remain disabled.

CI installs the containers with a short-lived test certificate, checks HTTPS
routing and authenticated login, and restores a synthetic dump into an empty
PostgreSQL volume. It does not replace physical printer/scanner tests, provider
credentials, production backup monitoring, or client acceptance.

## Mobile barcode scanner

A phone paired from the POS screen (`Phone scanner` beside the barcode box)
acts as a wireless barcode reader: its camera scans EAN-13, EAN-8, UPC-A,
UPC-E, Code 128, Code 39 and ITF barcodes and each scan is added by the
existing POS lookup and cart logic, with an acknowledgement back to the
phone. Pairing is a single-use, five-minute QR code bound to the cashier's
open shift at one till; the phone gets a dedicated scanner-session token
that can reach no other API surface, and closing the shift or signing out
revokes it. Setup, HTTPS/Tailscale requirements and troubleshooting:
[`docs/MOBILE-SCANNER.md`](docs/MOBILE-SCANNER.md).

## Quick start (local development)

### API

```bash
cd apps/api
python -m venv .venv && . .venv/bin/activate
pip install -r requirements/dev.txt
cp ../.env.example .env        # then fill in local values
python manage.py migrate
python manage.py runserver     # http://127.0.0.1:8000
```

### Frontend

```bash
cd frontend
# Node.js 24 LTS (also used by CI)
npm ci
npm run dev                    # http://localhost:5173, proxies /api → :8000
```

#For intentional LAN or tailnet development, set `VITE_DEV_HOST=0.0.0.0` and set `VITE_DEV_ALLOWED_HOSTS` to the comma-separated hostnames you actually use. The dev server defaults to loopback and must not be used as a production server.

## Tests

```bash
# API (Django + DRF, PostgreSQL)
cd apps/api && pytest

# Frontend
cd frontend && npm test && npm run build
```

## Documentation map

| Document | What it answers |
|---|---|
| [`docs/SELF-HOSTED-DEPLOYMENT.md`](docs/SELF-HOSTED-DEPLOYMENT.md) | Client-owned VPS installation, security, backups and recovery |
| [`docs/PRODUCTION-READINESS.md`](docs/PRODUCTION-READINESS.md) | Release gates and client acceptance |
| [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) | How it ships: topology, every environment variable, release and rollback procedure |
| [`docs/MOBILE-SCANNER.md`](docs/MOBILE-SCANNER.md) | Phone barcode scanner: pairing, HTTPS/Tailscale setup, security model, troubleshooting |
| [`docs/API.md`](docs/API.md) | Conventions (auth, pagination, idempotency, money) and the route map |
| [`docs/security.md`](docs/security.md) | Every control with its named location, plus the accepted limitations |
| [`docs/database/schema.md`](docs/database/schema.md) | Tables, invariants, tenant/branch scoping |
| [`docs/architecture/decisions.md`](docs/architecture/decisions.md) | The ADR log — why the system is shaped the way it is |

## Principles

- Financial and inventory records are **append-only**; corrections are
  reversals, refunds and new counts — never silent rewrites.
- **Authorization is enforced server-side**; hiding a button is a
  convenience, not a control.
- **Secrets live in the environment only**, with fail-closed boot
  behaviour, and no live payment credentials in the repository.
- Every phase ships with its tests; a claim that is not tested is a claim
  that does not exist.
