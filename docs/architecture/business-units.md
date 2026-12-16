# Business modes and business units

ZenPOS is a single-tenant-workspace platform per organization, not a separate
application per department. An organization chooses one operating mode during
onboarding:

- `RETAIL`: retail workspace.
- `RESTAURANT`: restaurant workspace.
- `HYBRID`: retail and restaurant workspaces in the same organization.

Every existing organization is migrated to `RETAIL` to preserve its current
navigation and POS behaviour.

A `BusinessUnit` is an operational department inside a physical branch. Hybrid
onboarding creates a Supermarket unit and a Restaurant unit under the first
branch. Restaurant onboarding creates a Restaurant unit; retail onboarding
creates a Retail unit. More units can be added within the capabilities enabled
by the organization's operating mode.

Business units are a reporting and workflow dimension, not an inventory silo.
The organization catalogue and branch stock balance remain shared. When a
restaurant consumes an ingredient also sold by the supermarket, the later
recipe-consumption workflow must write a stock movement against that same
branch/product balance and attribute the movement to the restaurant unit. It
must never create a second copy of the ingredient balance.

## API

- `GET /api/v2/business-units/`: list units in the caller's organization.
- `POST /api/v2/business-units/`: create a unit (requires `settings.manage`).
- `PATCH /api/v2/business-units/{id}/`: update a unit (requires `settings.manage`).

The API scopes records by organization and verifies that the selected branch
belongs to the caller's organization. The frontend's navigation visibility is
not an authorization boundary; every future restaurant endpoint must enforce
the same tenant and permission checks server-side.

## Follow-on implementation

This is the foundation only. Department attribution on sales and stock
movements, recipe inventory, restaurant orders, tables, kitchen tickets and
department-specific reports are separate phases. Do not infer that those
workflows are implemented merely because a business unit exists.


## POS and shared stock attribution (phase 14)

Sales now carry an optional `business_unit` foreign key. On a branch with
exactly one active unit, the API assigns it automatically so existing retail
and restaurant POS clients remain compatible. When a branch has multiple
active units, the POS must submit the selected `business_unit`; the API checks
that it is active and belongs to the cashier's organization and resolved sale
branch. Idempotent retries return the original sale before the new department
selection requirement is evaluated.

Inventory movements also carry an optional business unit. Sale deductions,
M-Pesa reservations, void/restoration movements, and return movements inherit
the originating sale's unit. The `BranchStock` key remains
`(branch, product)`, not `(branch, business_unit, product)`: both departments
therefore consume and replenish the same physical balance. No separate
department stock quantities are created.

Sales and inventory movement lists accept a `business_unit` query parameter.
The stock ledger response includes `business_unit` and
`business_unit_name`. Legacy records remain null/unattributed; no historical
department is guessed.


The browser POS loads active units from `GET /api/v2/business-units/?branch={branch_id}`.
For a branch with more than one active unit it requires a department choice
before checkout, locks that choice while the basket is non-empty, sends the
unit ID with cash and M-Pesa sales, and persists it in the offline cash queue.
A failed department lookup blocks checkout rather than risking an unattributed
or rejected sale after cash has been collected.

## Restaurant order foundation (phase 15)

Restaurant orders are now recorded against a branch and an active Restaurant
or Cafe business unit while using the same organization product catalogue as
retail. Each line snapshots the server-resolved unit price and tax; dine-in
orders require a table reference, while takeaway orders must not carry one.
The initial lifecycle is `OPEN -> SENT -> READY -> SERVED`, with cancellation
allowed before service. Invalid transitions are rejected and each transition
is audited.

This phase deliberately does not deduct inventory or mark an order paid. Stock
must move once through the shared branch/product inventory ledger when the
order is converted into a completed sale. Kitchen display tickets, real table
records and occupancy, menu modifiers, recipes/ingredient consumption,
settlement and customer-facing ordering remain follow-on work.

