# ZenPOS data protection readiness — working report

Updated 16 December 2026. This report replaces the earlier checklist asserting that legal pages and deletion workflows existed. It is not legal advice, an ODPC certificate, or a statement of completed compliance.

## Evidence and remaining work

| Control | Status |
| --- | --- |
| Public privacy notice | Implemented at `/privacy`; linked from public footer, login and workspace. Operator name/contact and deployment details require confirmation before production use. |
| Tenant-scoped access and role controls | Implemented in the Django API; continue cross-tenant authorization regression tests and verify deployment. |
| M-Pesa minimization | Current Django payment persistence path minimizes new diagnostic and callback data; inspect legacy backend, proxies, backups, historic rows and actual provider configuration before go-live. |
| Account/customer erasure | Limited privileged directory redaction implemented; regular DELETE only archives. Historical data and all other copies require separately authorized review; no whole-system erasure claim. |
| Rights requests | Privileged tenant-scoped structured export and count-only plan implemented. Identity verification, omitted-store review, secure delivery and other rights remain manual; no public endpoint. |
| Vendor contracts, data location and transfers | Pending per-installation review, including all cloud providers, authentication, communications, payment, tax and support services. |
| Client processing agreement | Draft template in `docs/privacy/data-processing-agreement.md`. Complete and obtain appropriate legal review and signatures before accessing client production personal data. |
| ODPC registration | Determine for each legal entity and role and actual sector; do not claim exemption or registration until verified. |
| Terms, refunds, cookie preferences | Separate legal/commercial decisions. The old report asserted routes that were not present. No new marketing trackers or blanket consent checkbox is introduced by this work. |
| Retention and incidents | Draft `docs/privacy/operations.md`; approve and test procedures for the actual deployment. |
| Live verification | Pending build/test, configuration and operator verification. |

## Release gates for the first supermarket/restaurant installation

1. Verify identity and monitored privacy contact; configure `VITE_PRIVACY_OPERATOR_NAME` and `VITE_PRIVACY_CONTACT_EMAIL` in the frontend build (public values only). Review the rendered `/privacy` route while signed out, signed in, and on mobile.
2. Determine actual controller/processor roles with the client, document the data flow and complete their privacy notice, applicable ODPC registration assessment and processing agreement. A client-owned VPS does not settle the roles by itself.
3. Inventory and approve live data destinations, including backups, support access and onward transfers. Confirm Daraja/eTIMS credentials and production log minimization without disclosing secrets.
4. Agree retention, request handling and breach procedures. Test access, correction, deletion/anonymization or restriction workflows in staging with synthetic data; keep required transaction/audit records and verify backup/restore behavior.
5. Confirm the client receives onboarding instructions, incident contacts, secure access roles, and handover/export and termination terms. Do not copy real customer data to dev or support devices without approval.

See [ODPC](https://www.odpc.go.ke/) and the [Data Protection Act 2019](https://www.odpc.go.ke/wp-content/uploads/2024/02/TheDataProtectionAct__No24of2019.pdf), [General Regulations 2021](https://www.odpc.go.ke/wp-content/uploads/2024/03/THE-DATA-PROTECTION-GENERAL-REGULATIONS-2021-1.pdf), and [Registration Regulations 2021](https://odpc.go.ke/wp-content/uploads/2024/03/THE-DATA-PROTECTION-REGISTRATION-OF-DATA-CONTROLLERS-AND-DATA-PROCESSORS-REGULATIONS-2021.pdf).
