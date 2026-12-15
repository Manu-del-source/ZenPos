# Restaurant recipes and ingredient stock

## Configure

1. Create inventory units in the catalogue (e.g. kg or litre with fractions enabled; piece without fractions). Set each raw ingredient's product to track inventory, give it the correct unit and landed cost, and receive/count stock **at the actual branch**.
2. Create the prepared dish as an active, non-stocked catalogue product, with its selling price and tax. Assign the dish to the restaurant department's menu through Restaurant setup.
3. Open **Edit recipe** on the menu item. Add the stock products and their quantities for one serving (maximum 50, precision 0.001 stock units). Save. Recipes are independent per department; the stock they consume is shared at branch level. Bottled drinks and other stocked finished products without recipes are billed as before.

## Dispatch, billing and corrections

- A draft order does not move stock. Sending it to the kitchen atomically deducts the total recipe ingredients across all its lines, validates real branch balances, creates immutable restaurant-preparation ledger movements, and snapshots the recipe and ingredient costs per dish. Insufficient stock leaves the order open; repeated sends cannot deduct twice. An ingredient unit change requires the recipe to be saved again before dispatch.
- Checkout uses the recipe cost at dispatch for the sale item's landed cost and the order's existing price and tax snapshot. Prepared meals do not deduct finished product stock again. Normal retail sales and non-recipe restaurant products keep their existing checkout stock flow.
- Ingredient usage is independent of payment. An unpaid order, failed M-Pesa attempt, void or refund must not restock a cooked meal or its ingredients. Cancelling before dispatch does not consume stock. Cancelling after dispatch retains the committed stock; if ingredients were not actually used, a manager must post a physical stock count/correction. Do not automatically reverse kitchen usage.
- Recipe dishes in a restaurant department cannot be billed using direct retail checkout there. Use restaurant orders. Recipes affect only dispatch through the assigned restaurant department; separate retail sales do not consume a recipe.
- Stock Ledger supports filtering for **Restaurant Use**. The signed movement is attributed to the department and branch, and references the restaurant order. The existing catalogue integer stock level remains compatibility-only; branch inventory is accurate to three decimal places.

## Upgrade

Existing menu entries have no recipe until a manager configures one. Historical and already-dispatched orders are not retroactively consumed; future kitchen dispatches use the recipe then configured. Changing or clearing a recipe does not modify previously dispatched orders. No automatic unit conversion or nested recipes, waste reversal, or live payment-provider testing is included.
