# Daily cash closeout and shift exports

Managers with branch-scoped `cash.review` permission can run **Reports → Daily
cash closeout**. Select a branch and the local business date. All closed sessions
whose closing timestamps fall on that date in the organization's configured
timezone are included, including overnight shifts closed that day. Open shifts
are excluded. The report is based on stored closing counts, expected cash and
variance, plus the append-only drawer movement ledger. It includes opening floats,
cash sales, refunds, manual cash movements and cash drops; combined totals are
across all matching shifts, not just the current page. The CSV exports every
matching shift (one row per shift, with currency, closing times, and review status).

This shift closeout remains separate from the branch X/Z business reports below.
It is not a VAT return, M-Pesa settlement report, or eTIMS integration. Opening
floats and manual movements are not sales. Review the existing finance reports
for broader revenue/payment figures; fiscal reporting and live provider
verification are separate tasks.
Missing legacy snapshots are flagged; do not treat incomplete totals as a
confirmed reconciliation.

A cashier can click **Download shift CSV** after closing their own shift. The
server checks ownership, closure status and branch access before returning the
report; it does not expose coworkers' shifts. Managers can download past
closeouts by date. Downloads are spreadsheet-safe and not publicly cached.

Endpoints:
- GET /api/v2/cash-sessions/daily-closeout/?branch=UUID&date=YYYY-MM-DD
  returns paginated sessions and all-matching totals. Append `&download=csv`
  to download all matching closed shifts. Requires cash.review at the branch.
- GET /api/v2/cash-sessions/UUID/own-closeout/ downloads a single closed
  session belonging to the authenticated user. Requires cash.close and
  branch access.

## Branch X and Z reports

Managers with branch `cash.review` can request an X preview for a local business
date. It includes sales, completed cash and M-Pesa payment legs, mixed-payment
sales, discounts, completed refunds, expenses, tax groups, and till cash
reconciliation. Open shifts appear with live expected cash and no actual count.
X is a preview and can change while trading continues.

A Z report can be finalized once for the current local business date after every
branch till is closed and pending payments and returns are resolved. Finalizing
stores a checksum-protected snapshot, appends an audit event, and prevents later
sales, till openings, expense entries or completed refunds against that date.
The unique branch/date constraint prevents duplicate closure. The API and Django
admin expose no edit or delete path for finalized reports. The page supports CSV
download and browser printing, including the browser's Save as PDF option.

Z reports are operational closeout records. They are not statutory fiscal Z
receipts, a VAT filing, provider reconciliation or KRA eTIMS submission. Report
amounts reflect rows recorded by the time of finalization; investigate missing
legacy shift snapshots before relying on cash totals.

Endpoints:
- GET /api/v2/cash-sessions/x-report/?branch=UUID&date=YYYY-MM-DD returns a live
  preview; requires `cash.review` and branch access.
- POST /api/v2/cash-sessions/z-report/ with `branch` and `date` finalizes the
  current local business day once; it refuses open till sessions or unresolved
  payments/returns.
- GET /api/v2/cash-sessions/z-report/?branch=UUID&date=YYYY-MM-DD returns the
  stored immutable snapshot. Append `&download=csv` for its export.
