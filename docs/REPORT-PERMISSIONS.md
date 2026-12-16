# Report access boundaries

Analytics and finance reports now intersect branch postings with branch-specific
`reports.view` role grants. No postings means the role still limits access if
granted at specific branches. Only a genuine organization-wide role with no
branch postings receives organization-wide information. A tenantless account
without platform superuser status is refused. Cross-branch transfers require
access to both source and destination so reports do not bypass transfer detail
authorization.

For branch-restricted reports, stock summaries aggregate only the accessible
BranchStock balances instead of disclosing organization-wide compatibility stock.
A missing branch balance contributes zero; use the branch-specific inventory alerts
and stock count to verify physical quantities. The catalogue product count remains
organization-wide because the catalogue is shared by branches. The outstanding
loyalty balance is organization-wide and withheld from branch-restricted users;
their loyalty movement totals still include accessible branches only.

Finance periods are inclusive on both calendar dates, using Django's active
timezone. The closeout report separately uses the organization's configured
timezone. This patch does not redesign accounting recognition dates, payment
reconciliation, or tenant data migrations.
