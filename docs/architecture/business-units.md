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
