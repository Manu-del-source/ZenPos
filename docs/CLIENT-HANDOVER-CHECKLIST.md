# ZenPOS hybrid client handover checklist

Use this checklist for the supermarket + restaurant pilot. Keep the release
commit, operator and client sign-off with the handover record. Do not record
passwords, API keys or customer phone numbers here.

## Before the handover

- [ ] Confirm the scope with the owner: whole-unit products or weighing scale
  and fractional checkout; required barcode formats/labels; discount policy;
  restaurant table count; reservation and QR requirements; number of tills.
- [ ] Confirm whether the client already has approved live payment credentials,
  the required tax integration, verified SMTP, domain and VPS credentials.
- [ ] Use only a reviewed commit with passing CI (including hybrid acceptance
  test and self-hosted container recovery test). Record the commit SHA.
- [ ] Rehearse the install on a separate test server: start the stack, inspect
  TLS and health, sign in, test email invitation, restore a synthetic backup.
- [ ] Confirm an encrypted off-server backup location, accountable operator,
  alerts, recovery time target, retention agreement and tested restore process.
- [ ] Obtain approved opening catalogue, stock counts, menu, recipes, taxes and
  supplier records. Verify client privacy contact and authorized support scope.

## On-site walkthrough and sign-off

| Role | Demonstration | Pass / notes |
| --- | --- | --- |
| Owner | Invite manager, cashier, waiter, kitchen staff; verify branch access | |
| Cashier | Open float; scan three retail products; cash pay and print receipt | |
| Supervisor | Request/approve return; stock and refund ledger reconcile | |
| Waiter | Create table order; send; add a round; transfer to empty table | |
| Kitchen | See same order, ready individual lines; no management data | |
| Waiter | Serve each line; split into two guest bills | |
| Cashier | Settle both bills, retry safely; verify receipts and freed table | |
| Manager | Compare cash closeout and report totals to actual drawer count | |
| Manager | Confirm catalogue import, inventory, branch alerts and reporting | |
| Operator | Verify printer, scanner, drawer, kitchen device, and network recovery | |
| Operator | Run backup, verify off-site copy, demonstrate isolated restore | |
| Owner | Review supported/disabled functions and acknowledge test outcomes | |

Live payment settlement, fiscal invoicing, physical peripherals and client
sign-off cannot be proved by local unit tests or synthetic CI. Run only
synthetic transactions until those required capabilities are cleared. A feature
that is required by the client but unimplemented or unverified is a go-live
blocker, not a promise of future availability. No unsupported fiscal document
or unverified payment should be presented as accepted or paid.

## Release decision

- Release commit:
- Test environment / time:
- Client representative:
- Operator:
- Outstanding blocking questions:
- Optional features agreed to be deferred:
- Go / no-go decision and date:

No-go: Any failure in pricing, stock, cash reconciliation, tenant/branch access,
backup/restore, or a client-required workflow. If the client agrees to a
restricted pilot instead of live trading, document exactly what is disabled.
