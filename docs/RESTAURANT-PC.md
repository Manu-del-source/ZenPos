# Two computers, one ZenPOS server

Use the same HTTPS ZenPOS address and organisation on both computers. A server running on a separate machine needs a hostname reachable from both PCs. A localhost address points to the current PC. Keep the database private to the server.

## Before opening

1. Use a Hybrid business for a supermarket and restaurant together. Confirm the branch has an active restaurant or café department and two distinct tills, for example Supermarket 01 and Restaurant 01. Set up the menu and tables in Restaurant setup.
2. Use separate staff logins with access to the correct branch. A cashier can settle orders and manage their own shift. A waiter can take orders. If a single employee performs both jobs, assign an approved role with both sets of permissions. A station preference never grants permissions.
3. On the supermarket PC, keep the standard workspace and select Supermarket 01 in My Shift.
4. On the restaurant PC, sign in with restaurant setup access. In Restaurant setup, select the branch and department, choose the closed Restaurant 01 till (or use Register a new till with till management permission if it does not exist) under This computer, then click Use this restaurant till. Sign out.
5. Sign in as the restaurant cashier, open My restaurant shift, count the float and check the till name. Return to restaurant orders. Confirm that a waiter can send an order and the cashier can settle the served order. Use test transactions in staging, never a real payment for setup.
6. Reconcile and close each drawer independently. Confirm that both the normal and split bill screens only offer the assigned open restaurant till and that the supermarket shift stays open when the restaurant closes.

## Moving PCs

Close the old shift and sign out other tabs first. In Restaurant setup choose Restore standard workspace on the old browser, then repeat setup on the new one. Changing workspace never closes a shift. This is a browser preference per organisation and site address. Clearing site data, private browsing or changing browsers requires setup again. It is not a server-side device lock. Check the till name before opening each shift.

If access is missing, check the account, branch, department and active till. If another operator has an open shift, complete handover with a supervisor. Do not use the supermarket drawer as a substitute.
