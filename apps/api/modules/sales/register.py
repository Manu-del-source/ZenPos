"""Branch-scoped register commands for the cashier terminal."""

from decimal import Decimal

from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from rest_framework import serializers as s
from rest_framework.exceptions import PermissionDenied

from modules.accounts.models import Employee, User
from modules.accounts.permissions import user_has_permission_at_branch as has
from modules.accounts.permissions import user_may_operate_at_branch as may
from modules.accounts.stations import allows_till, check_sale, station
from modules.branches.models import Branch, CashMovement, CashSession
from modules.branches.services import record_cash_movement, session_cash_totals
from modules.core.audit import record_audit
from modules.customers.models import Customer
from modules.loyalty.models import LoyaltyAccount
from modules.loyalty.services import apply_ledger, award_sale_points_if_paid, rule_for
from modules.payments.models import Payment

from .models import Sale, SaleReturn
from .serializers import SaleReturnSerializer, SaleSerializer, _money, compute_line_money
from .services import complete_return, record_sale_cash_in


def require(ok, message):
    if not ok:
        raise s.ValidationError({"detail": message})


def money(n):
    return s.DecimalField(10, 2, min_value=Decimal(0)).run_validation(n)


def key(x):
    return s.UUIDField().run_validation(x)


def verify(user, d, b=None, permission=None):
    limit = f"register-auth-{user.pk}-{permission or 'unlock'}"
    if cache.get(limit, 0) >= 5:
        raise PermissionDenied("Wait one minute before trying again.")
    actor = (
        user
        if not permission
        else User.objects.filter(
            organization_id=user.organization_id, username=str(d.get("manager", "")), is_active=True
        )
        .exclude(pk=user.pk)
        .first()
    )
    if (
        not actor
        or not actor.check_password(str(d.get("password", "")))
        or (
            permission
            and (
                not may(actor, b.pk)
                or not has(actor, permission, b.pk)
                or Employee.objects.filter(user=actor).exclude(status="ACTIVE").exists()
            )
        )
    ):
        cache.set(limit, cache.get(limit, 0) + 1, 60)
        raise PermissionDenied("Account, password or branch permission incorrect.")
    cache.delete(limit)
    return actor


class RegisterSale(SaleSerializer):
    def _price_lines(self, items):
        lines = super()._price_lines(items)
        discount = self.context["discount"]
        if not discount:
            return lines
        gross = sum(x["subtotal"] + x["tax_amount"] for x in lines)
        require(discount < gross, "Discount must be less than total.")
        used = running = 0
        for line in lines:
            amount = line["subtotal"] + line["tax_amount"]
            running += amount
            target = _money(discount * running / gross)
            net = amount - target + used
            used = target
            if amount:
                line["tax_amount"] = _money(line["tax_amount"] * net / amount)
                line["subtotal"] = net - line["tax_amount"]
        return lines


@transaction.atomic
def run(view, request):
    u, d = request.user, request.data
    require(isinstance(d, dict), "Invalid command.")
    op = d.get("op")
    require(isinstance(op, str), "Choose a register action.")
    if op == "unlock":
        verify(u, d)
        return {"ok": True}
    org = u.organization
    branches = Branch.objects
    if op in ("pay", "drop", "return", "void"):
        branches = branches.select_for_update()
    b = branches.filter(pk=key(d.get("branch")), organization=org, is_active=True).first()
    require(b, "Select an active branch.")
    view.assert_branch_access(b.pk)
    view.assert_branch_permissions(b.pk)
    staff = station(u)
    require(not staff or staff.branch_id == b.pk, "Check your assigned branch.")

    def permit(code):
        if not has(u, code, b.pk):
            raise PermissionDenied("Access requires " + code)

    def audit(action, actor, obj, **fields):
        record_audit(
            action="register." + action,
            actor=actor,
            request=request,
            branch=b,
            entity_type=obj._meta.model_name,
            entity_id=obj.pk,
            after={"cashier": str(u.pk), **fields},
        )

    term = str(d.get("term", "")).strip()[:120]
    people = Employee.objects.filter(organization=org, branch=b, status="ACTIVE")
    if op == "staff":
        return [
            {
                "id": str(e.pk),
                "name": str(e.first_name + " " + e.last_name).strip() or e.employee_number,
            }
            for e in people.filter(
                Q(first_name__icontains=term)
                | Q(last_name__icontains=term)
                | Q(employee_number__icontains=term)
            )[:25]
        ]
    if op in ("search", "resume"):
        from modules.catalog.models import Product, ProductBarcode
        from modules.catalog.views import ProductViewSet

        if not has(u, "products.scan", b.pk):
            permit("products.view")
        if op == "resume":
            product = Product.objects.filter(organization=org, is_active=True, pk=key(term)).first()
            require(product, "Product no longer available.")
            return ProductViewSet()._scan_response(product, b, False).data
        require(term, "Enter a product, SKU or barcode.")
        codes = ProductBarcode.objects.filter(organization=org, barcode=term).values("product_id")
        products = (
            Product.objects.filter(organization=org, is_active=True)
            .filter(Q(pk__in=codes) | Q(name__icontains=term) | Q(sku__icontains=term))
            .order_by("name")[:15]
        )
        result = []
        for p in products:
            data = ProductViewSet()._scan_response(p, b, False).data
            part = compute_line_money(p, Decimal(1))
            data["displayPrice"] = str(part["subtotal"] + part["tax_amount"])
            data["registerBarcode"] = p.barcodes.filter(organization=org).order_by(
                "-is_primary"
            ).values_list("barcode", flat=True).first() or "ZP-ID:" + str(p.pk)
            result.append(data)
        return result
    if op == "customers":
        permit("customers.manage")
        require(len(term) >= 2, "Enter at least two characters.")
        rule = rule_for(org)
        return [
            {
                "id": c.pk,
                "name": c.name,
                "last": c.phone[-4:],
                "points": LoyaltyAccount.objects.filter(organization=org, customer=c)
                .values_list("points_balance", flat=True)
                .first()
                or 0,
                "rule": f"{rule.points} pts per KES {rule.amount}" if rule else "Earning disabled",
            }
            for c in Customer.objects.filter(organization=org).filter(
                Q(name__icontains=term) | Q(phone__icontains=term)
            )[:15]
        ]
    refund_action = op in ("receipt", "return")
    if refund_action:
        # The operator must sign in as themselves. Never borrow a manager login.
        permit("sales.refund")
        permit("returns.request")
        permit("sales.view")
    sessions = CashSession.objects.select_for_update()
    if not refund_action:
        sessions = sessions.filter(opened_by=u)
    session = sessions.filter(
        organization=org, branch=b, till_id=key(d.get("till")), status="OPEN"
    ).first()
    require(
        session and session.till.is_active and (not staff or allows_till(staff, session.till)),
        "Open your assigned till first.",
    )
    reason = str(d.get("reason", "")).strip()[:120]
    if op == "void":
        manager = verify(u, d, b, "sales.refund")
        require(reason, "Enter a reason.")
        audit("discard_basket", manager, session, reason=reason, items=d.get("items", []))
        return {"ok": True}
    if op == "drop":
        manager = verify(u, d, b, "cash.adjust")
        ref = "DROP-" + str(key(d.get("ref")))
        amount = money(d.get("amount"))
        require(amount > 0 and reason, "Enter the amount and handover reason.")
        old = CashMovement.objects.filter(session=session, reference=ref).first()
        if old:
            require(
                old.amount == amount and old.reason == reason,
                "Already recorded. Check cash movements.",
            )
            return {"ok": True}
        require(
            amount <= session_cash_totals(session)["net_movements"],
            "Amount exceeds available sales cash.",
        )
        row = record_cash_movement(
            session=session,
            movement_type="CASH_DROP",
            amount=amount,
            reason=reason,
            actor=manager,
            reference=ref,
            request=request,
        )
        audit("drop", manager, row, amount=str(amount), reason=reason)
        return {"ok": True}
    if refund_action:
        sale = (
            Sale.objects.select_for_update()
            .filter(
                organization=org,
                branch=b,
                cash_session=session,
                sale_number__iexact=term,
                status="COMPLETED",
                payment_method="CASH",
            )
            .first()
        )
        require(
            sale, "Use a cash receipt from this open till. Other refunds need back office review."
        )
        check_sale(u, sale)
        require(
            not SaleReturn.objects.filter(
                sale=sale, status__in=["REQUESTED", "AUTHORIZED"]
            ).exists(),
            "Return already pending.",
        )
        available = [
            {
                "id": str(x.pk),
                "name": x.product.name,
                "qty": str(x.quantity_returnable),
                "fraction": x.unit_allows_fraction,
            }
            for x in sale.items.select_related("product").order_by("pk")
            if x.quantity_returnable > 0
        ]
        require(available, "No items left to return.")
        if op == "receipt":
            return {"items": available, "full": bool(sale.customer_id or sale.discount_amount)}
        require(available == d.get("snapshot"), "Receipt changed. Look it up again.")
        verify(u, d)
        from modules.branches.zreports import ensure_sale_date_not_finalized

        from .views import _next_return_number

        ensure_sale_date_not_finalized(b, sale)
        qty = d.get("qty", {})
        require(isinstance(qty, dict), "Invalid quantities.")
        lines = []
        for item in available:
            n = s.DecimalField(14, 3, min_value=Decimal(0)).run_validation(qty.get(item["id"]) or 0)
            require(
                not (sale.customer_id or sale.discount_amount) or n == Decimal(item["qty"]),
                "Member and discounted receipts require full return.",
            )
            require(item["fraction"] or n == int(n), "Return whole items only.")
            if n:
                lines.append(
                    {"sale_item": item["id"], "quantity": n, "restock": d.get("restock") is True}
                )
        form = SaleReturnSerializer(
            data={
                "sale": sale.pk,
                "lines": lines,
                "reason": "CUSTOMER_CHANGE",
                "refund_method": "CASH",
            },
            context={"request": request},
        )
        form.is_valid(raise_exception=True)
        ret = form.save(requested_by=u, number=_next_return_number())
        require(
            ret.refund_amount <= session_cash_totals(session)["net_movements"],
            "Not enough drawer cash.",
        )
        complete_return(sale_return=ret, actor=u, request=request)
        audit("refund", u, ret, amount=str(ret.refund_amount), sale_cashier=str(sale.cashier_id))
        return {"refund": str(ret.refund_amount)}
    require(op == "pay", "Unknown operation.")
    permit("sales.view")
    ref = str(key(d.get("ref")))
    # Store only the replay signature. Payment credentials must never reach receipts.
    fields = {
        k: d.get(k)
        for k in (
            "branch",
            "till",
            "items",
            "customer",
            "seller",
            "points",
            "discount",
            "cash",
            "received",
            "mpesa",
            "card",
            "unit",
        )
    }

    require(
        isinstance(fields["items"], list) and 0 < len(fields["items"]) <= 2000,
        "Enter a basket of up to 2,000 lines.",
    )
    for line in fields["items"]:
        require(
            isinstance(line, dict) and set(line) == {"product", "quantity"},
            "Expected a product and quantity.",
        )

    def result(sale):
        require(
            sale.cashier_id == u.pk
            and sale.cash_session_id == session.pk
            and sale.receipt_details.get("register") == fields,
            "Payment reference already used. Check receipts.",
        )
        return {
            "id": sale.pk,
            "sale_number": sale.sale_number,
            "total_amount": str(sale.total_amount),
        }

    existing = Sale.objects.filter(organization=org, client_reference=ref).first()
    if existing:
        return result(existing)
    discount, cash, received, mpesa, card = [
        money(d.get(k, 0)) for k in ("discount", "cash", "received", "mpesa", "card")
    ]
    points = s.IntegerField(min_value=0, max_value=999999).run_validation(d.get("points", 0))
    manager = (
        verify(u, d, b, "sales.refund" if discount else "loyalty.manage")
        if discount or points
        else u
    )
    if points:
        require(org.currency == "KES", "Redemption is configured for KES only.")
        require(
            has(manager, "loyalty.manage", b.pk) and rule_for(org) and d.get("customer"),
            "Active member, earning rule and loyalty approval required.",
        )
        customer = (
            Customer.objects.select_for_update()
            .filter(organization=org, pk=s.IntegerField().run_validation(d["customer"]))
            .first()
        )
        require(
            customer
            and LoyaltyAccount.objects.filter(
                customer=customer, points_balance__gte=points
            ).exists(),
            "Insufficient points.",
        )
        discount += points
    require(received >= cash and (cash or not received), "Invalid cash tender.")
    if mpesa or card:
        require(d.get("confirmed") is True, "Confirm payment on merchant device first.")
    payload = {"branch": b.pk, "till": session.till_id, "client_reference": ref}
    if d.get("unit"):
        payload["business_unit"] = d["unit"]
    if d.get("customer"):
        permit("customers.manage")
        payload["customer"] = d["customer"]
    seller = None
    if d.get("seller"):
        seller = people.filter(pk=key(d["seller"])).first()
        require(seller, "Choose an active salesperson at this branch.")
    items = d.get("items")
    payload["items"] = [{"product": x.get("product"), "quantity": x.get("quantity")} for x in items]
    payload["payment_method"] = "SPLIT" if mpesa or card else "CASH"
    if not (mpesa or card):
        payload["cash_received"] = received
    form = RegisterSale(data=payload, context={"request": request, "discount": discount})
    form.is_valid(raise_exception=True)
    sale = form.save(cashier=u, discount_amount=discount)
    if form.replayed:
        return result(sale)
    require(
        sale.cash_session_id == session.pk and cash + mpesa + card == sale.total_amount > 0,
        "Total changed. Check prices and payments.",
    )
    sale.receipt_details.update(
        register=fields, salesperson=(seller.first_name + " " + seller.last_name if seller else "")
    )
    sale.save(update_fields=["receipt_details"])
    if card:
        Payment.objects.create(
            sale=sale, method=Payment.Method.CARD, amount=card, status="COMPLETED", received_by=u
        )
    if cash and (mpesa or card):
        from modules.payments.services import complete_cash_payment

        complete_cash_payment(sale=sale, amount=cash, received_by=u)
        record_sale_cash_in(sale=sale, amount=cash, actor=u, request=request)
    if mpesa:
        from modules.payments.manual import confirm_manual_mpesa

        confirm_manual_mpesa(sale=sale, amount=mpesa, user=u, request=request)
    award_sale_points_if_paid(sale, actor=u, request=request)
    if points:
        apply_ledger(
            customer=sale.customer,
            points=-points,
            action="REDEEM",
            branch=b,
            reference_type="register",
            reference_id=sale.pk,
            actor=manager,
            request=request,
        )
    if sale.customer_id:
        from modules.loyalty.models import LoyaltyLedger

        sale.receipt_details.update(
            earned=LoyaltyLedger.objects.filter(
                customer=sale.customer,
                action="EARN",
                reference_type="sale",
                reference_id=str(sale.pk),
            )
            .values_list("points", flat=True)
            .first()
            or 0,
            balance=LoyaltyAccount.objects.filter(customer=sale.customer)
            .values_list("points_balance", flat=True)
            .first()
            or 0,
        )
        sale.save(update_fields=["receipt_details"])
    audit(
        "paid",
        manager,
        sale,
        discount=str(discount),
        card=str(card),
        cash=str(cash),
        mpesa=str(mpesa),
        seller=str(d.get("seller") or ""),
    )
    return result(sale)
