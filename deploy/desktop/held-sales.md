# Held sales

Press F2 to hold the current unpaid basket. Wait for the confirmation before
leaving the register. F5 shows your saved baskets for this branch and
department, including holds from earlier shifts. Resume checks current
prices and stock. If another basket is on screen, the database holds it in
the same transaction that recalls the selected basket.

Recall history retains the original lines. A recall does not prove payment.
Check receipts and sales history before recreating a previously recalled sale.
From the register, open the account menu at the top right and choose Recent
receipts. Only staff with sales viewing permission can open this list.
Holds do not reserve stock or count as revenue.

Desktop uses the installed local PostgreSQL database without internet.
Separate standalone PCs have separate databases. Include the database in
normal backups. On a server deployment, update both API and frontend and
apply migrations before reopening checkout.

Before upgrading older releases, finish existing tab-only baskets or record
their contents while still signed in. Previous versions discarded those
baskets at sign-out. This change cannot restore previously erased data.
