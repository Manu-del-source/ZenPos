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


## Additional rounds on an existing order

Waiters may open **Add items** on an unbilled order. Adding to an open draft does not move stock until its first kitchen dispatch. Adding to an already dispatched, ready or served-but-unbilled order immediately sends the new lines to the kitchen; only those lines consume recipe ingredients. Previously ready or served lines keep their own preparation status, prices and ingredient cost snapshots.

The server checks the observed order revision and state, and uses a unique addition reference to return the same order if a connection drops after saving. A stale kitchen ticket cannot acknowledge a later round. The bill remains one tab for the table and cannot be created until all lines are served; once any bill is created (even before M-Pesa settlement), no new rounds are accepted. If the order has already served items, cancelling the entire tab is prohibited. A waiter must let all pending lines become ready before marking the remaining lines served.

At upgrade, existing line preparation statuses follow their parent order status. Prior ledger entries and recipe snapshots are untouched. Older clients that omit the revision continue working on original, unmodified orders, but must refresh/update to act on any order with added items. Table transfers, split bills, individual-line cancellation and partial service acknowledgement are not part of this change.
