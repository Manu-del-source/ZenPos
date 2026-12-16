# ZenPOS privacy operations — proposed release runbook

Adapt this to each client and obtain written approval. No live data deletion or production configuration changes are authorized by this document.

## Privacy rights and case handling

The client/controller receives requests for its customers, staff and suppliers; ZenPOS assists only with authorized instructions. If ZenPOS acts as an independent controller for its website or own contacts, the operator receives those requests directly. Verify identity proportionately, use a secure channel, never request passwords/OTP/payment PINs, and avoid creating extra data copies. Record case ID, type, receipt, relevant controller, due date, verification, decision and completion; restrict evidence access. Review the General Regulations: access within 7 days (r. 9), rectification and erasure generally 14 days, portability generally 30 days; confirm deadlines and exceptions for each request. Set shorter internal response times.

Export only records the individual is entitled to receive, avoid other people's personal data and internal secrets, and deliver through verified channels. Requests received by the processor should be forwarded immediately to the controller.

## Retention and erasure design

The current customer directory's DELETE sets `deleted_at` and is a reversible archive. A new sale/receipt/loyalty record may need business and tax retention; the identity fields need separate necessity assessment. Do not archive and claim the data has been erased.

For an approved erasure case:

1. Identify the correct organization and verified customer/staff record, with a second review before any destructive action. Enumerate current and archived directory entries, transactions/receipts, loyalty records, audit snapshots, offline queues and device storage, imported/legacy data, logs, third-party and backup copies. Do not use a global phone search that crosses tenants.
2. Determine the information still legally necessary, document reasons and restrict unnecessary processing while assessing holds. Agree retention for financial and tax records with the business and adviser.
3. Plan a transaction-safe pseudonymization/anonymization or deletion operation for only authorized data. Preserve referential integrity, sale totals, tax and accounting reconciliation and loyalty integrity. Remove or replace direct identifiers only when authorized; verify duplicate values, denormalized copies and audit-text fields. If remaining links permit re-identification, describe it as pseudonymization (not anonymous data).
4. Verify on synthetic staging data: scoped access and denial across tenants; idempotent retries; no clear phone/name in audit of the erasure itself; no accidental transaction deletion or loyalty imbalance; explicit legal holds; report only case reference/counts; fail safely on partial failure. Review old raw payment phone numbers and legacy stores separately.
5. Integrate approved backup expiration and safe restore/reapply procedure; instruct processors to delete/restrict relevant copies; record completion, residual legal holds and contact the individual through the controller.

A **limited** directory redaction and structured export command are available in the Django API source. This does not erase audit text, provider payloads, tax documents, receipt history, offline devices, legacy systems or backups. Those stores still require controller-approved review. Do not run broad DB deletion scripts or alter live financial/audit history based on this runbook alone.

### Privileged command (Django API, staging first)

The command is not an API endpoint and does not grant a user role. Use a restricted administrative shell, the correct client database, and the approved controller case procedure. Confirm that the organization UUID and customer integer ID refer to the verified subject; use a random case UUID, never a name, phone or ID document number as a CLI argument. `--authorized` is an operator attestation, not identity verification or authorization technology. Record who approved and ran the operation in the secure case record.

Read-only plan (counts only):

```bash
cd apps/api
python manage.py customer_privacy plan \
  --organization "$ORG_UUID" --customer "$CUSTOMER_ID" \
  --case-id "$CASE_UUID" --authorized
```

Reviewed structured access export (only the specified directory customer and linked, tenant-attributed structured retail records; raw audit and payment payloads, credentials, other payer information, staff identifiers and arbitrary free text are omitted):

```bash
python manage.py customer_privacy export \
  --organization "$ORG_UUID" --customer "$CUSTOMER_ID" \
  --case-id "$CASE_UUID" --authorized --output "$PRIVATE_ABSOLUTE_JSON_PATH"
```

The new file is created with owner-only permissions and never overwrites an existing file. The command records an export audit event without personal details. Review every exported field and omitted evidence before release to the requester, encrypt the transfer, keep it in an access-controlled location (not the repository or a shared folder), and securely dispose of the working copy when the case permits. If related data is missing tenant attribution, the command fails closed; review legacy records manually. For a redacted directory that is no longer reliably linked to a verified person, manual review is required.

Directory-only de-identification: run only with written controller authorization, a second reviewer, no legal/evidence hold, resolved payments/returns/loyalty and an approved maintenance window (no concurrent sales, updates or offline sync for the target). The customer must already be archived. Migration adds a marker and database constraint; existing customers are not changed.

```bash
python manage.py customer_privacy redact-directory \
  --organization "$ORG_UUID" --customer "$CUSTOMER_ID" \
  --case-id "$CASE_UUID" --authorized --no-legal-hold \
  --confirm-target "$ORG_UUID:$CUSTOMER_ID"
```

This clears the directory name/phone, prevents normal restore, and records a case-reference-only audit event in the same transaction. It preserves linked sales, returns, payments and loyalty records; it refuses active customers, inconsistent links, pending payments/returns or nonzero loyalty balances. It does not confirm full anonymization, does not clear prior audit rows or other copies, and must never be scheduled for bulk or automatic use. Document residual records and their legal basis; complete authorized manual review of other stores before reporting the case closed.

## Retention register (complete with client)

Document data class, processing purpose, legal grounds, trigger, approved retention period, accountable owner, review frequency, holds, deletion/return method and backups. Review periodically and after changes. Proposed intervals are business policy choices subject to legal needs, not statutory assertions.

- Staff accounts/roles: review on employment termination; disable access promptly; preserve required payroll, audit or evidence records only as needed.
- Active and archived customer directory, loyalty, restaurant and contact data: review on relationship ending and after inactivity; retain necessary records separately from optional contacts.
- Sales, payment references, tax and accounting: business/legal record requirements; protect integrity and confirm required retention with counsel/accountant.
- Logs, security events, audit snapshots: define a justified period, restrict access and redact where authorized.
- Offline queues and local drafts: reconcile before expiry; never silently discard unresolved sales; restrict till access and review history and storage.
- Provider copies/backups: define rotation and restore workflow; know location and deletion limits.

## Vendor / international processing inventory

For every actual service record legal entity and role, data fields, purpose, countries for storage/backups/support, onward recipients, contract/transfer evidence, approved retention/security/incident terms, owner and review date. Depending on deployment assess client VPS/host, database, Vercel, Render, Neon, Safaricom Daraja, eTIMS/KRA, SMTP/email, optional Google authentication, backup and monitoring/support tools. Confirm which are actually used; the legacy and Django stacks differ. Do not assume every provider is a processor or that a public policy is a valid transfer safeguard.

## Incident response

On discovery, record awareness time, restrict access and preserve evidence, assess harm and identify the controller, affected records, recipients and containment. Notify the controller without delay if acting as processor (where reasonably practicable within 48 hours); use the shorter agreed contractual target if applicable. The controller reports qualifying breaches to the ODPC within 72 hours of awareness and informs affected individuals where required. Document investigation, communications, reason for delay, corrective actions and recovery testing. Store incident details in an access-controlled location, never in a public issue or raw support dump.

## Legal references

- Kenya Data Protection Act 2019: https://www.odpc.go.ke/wp-content/uploads/2024/02/TheDataProtectionAct__No24of2019.pdf
- Data Protection (General) Regulations 2021: https://www.odpc.go.ke/wp-content/uploads/2024/03/THE-DATA-PROTECTION-GENERAL-REGULATIONS-2021-1.pdf
- ODPC registration requirements: https://www.odpc.go.ke/faqs/
