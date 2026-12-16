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

The report is not a statutory Z report, VAT return, revenue report, M-Pesa
settlement report, or eTIMS integration. Opening floats and manual movements are
not sales. Review the existing finance reports for broader revenue/payment
figures; fiscal reporting and live provider verification are separate tasks.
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
