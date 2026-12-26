# Scan-to-inventory

Scanning a product barcode at the **Inventory** screen now does the whole
first-mile job: it finds the product (or registers it), and it records the
stock against the branch the employee actually works in. This is the
workflow that the branch-scoped `inventory.adjust` fix exists for — an
Inventory Manager posted to one shop can open and correct stock there
without an organization-wide grant.

## The two outcomes of one scan

1. **Unknown barcode.** The screen says *Not in the catalogue* and offers
   **Register with opening stock**. The product form opens with the barcode
   filled in. Saving writes the product **and** its opening balance in one
   transaction, at the selected branch.
2. **Known barcode.** The screen shows the product and its current balance,
   and (for an employee holding `inventory.adjust` at that branch) a small
   form to record the quantity received and a reason. That is a branch-scoped
   stock adjustment: it names the branch, the quantity, the employee and why.

Deliveries should still go through **Goods Receiving** so the purchase order
and supplier are part of the record; the scan form is for the stock that
arrives without a purchase order (a transfer in, a correction, an opening
balance at a second shop).

## Branch context is mandatory

Opening stock and stock adjustments always belong to a branch. There is no
silent "current branch" on the server:

- an employee posted to exactly **one** branch sees it preselected;
- an employee posted to **several** branches must pick one before stock can
  be recorded;
- an employee posted to **none** is told to ask an administrator for a branch
  posting — head-office staff can still adjust organization-wide, but only
  with an unrestricted `inventory.adjust` grant and only by asking for it.

Requests that try to change stock at a branch they are not posted to are
refused by the server even if the client sends the id, and a branch from
another organization is a validation error, never a cross-tenant write.

## API

| Call | Purpose |
| --- | --- |
| `POST products/` with `opening_stock`, `opening_stock_branch`, `opening_stock_reason`, `opening_stock_reference` | Register a product and open its balance atomically |
| `POST opening-stock/` | Open a balance for a product that already exists |
| `POST adjustments/` with `branch` | Branch-scoped stock adjustment |
| `POST adjustments/` with `scope: "organization"` | Head-office adjustment, needs an unrestricted grant |

`opening_stock_reference` (and `idempotency_key` on an adjustment) is the
client's retry key: sending the same value again returns the movement already
written instead of adding the stock twice. The server also refuses a second
opening balance for the same product and branch outright, and points at Goods
Receiving or an authorised adjustment for later stock.

## What the ledger shows

An opening balance is an `OPENING_BALANCE` movement in the append-only stock
ledger (`inventory-movements/`) carrying:

- the employee (`actor`),
- the branch,
- the signed quantity and the balance before/after,
- the timestamp (`created_at`),
- the reason (`notes`) — *Opening stock* by default, or whatever the scan
  form was told,
- the client reference, so the row can be matched to the request that made it.

Product and opening balance commit together or not at all. If the stock write
fails, the product row is rolled back with it; there is no "product without
its balance" state to clean up.

## Permission model (unchanged controls, narrower scope)

- `products.create` decides who may add catalogue rows.
- `inventory.adjust` decides who may change stock, **checked at the branch
  the stock moves in**.
- An organization-wide (branch-less) adjustment still requires
  `inventory.adjust` with no branch restriction, and must be requested with
  `scope: "organization"`.
- No role was widened, no check was disabled, and no Inventory Manager became
  an administrator. Tenant scoping is untouched: products and branches from
  another organization are rejected by the serializer and the scoping mixins.

## Errors an employee may see

Messages name the branch and the next step, because these are the errors a
shop actually hits:

- *"You are not posted to Karen. Ask an administrator to add that branch to
  your branch access…"*
- *"Permission inventory.adjust is not granted at Karen. Ask an administrator
  to grant it to your role at that branch…"*
- *"Organization-wide stock adjustments require inventory.adjust granted
  organization-wide… Choose a specific branch you are posted to…"*
- *"Opening stock for Milk 1L at Westlands has already been recorded. Add
  stock later with Goods Receiving (a purchase receipt) or an authorised
  stock adjustment."*
