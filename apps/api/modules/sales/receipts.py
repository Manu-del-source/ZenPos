"""Build sale receipts from the recorded prices, tax bands and payment ledger."""

from decimal import Decimal
from textwrap import wrap
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils import timezone

COLUMNS_80MM = 42
COLUMNS_80MM_WIDE = 48
COLUMNS_58MM = 32
DEFAULT_THERMAL_COLUMNS = COLUMNS_80MM


def receipt_details(organization, branch, till) -> dict:
    """Capture the store identity and terms at checkout for later reprints."""
    return {
        "organization_name": organization.name if organization else "",
        "currency": organization.currency if organization else "KES",
        "branch_name": branch.name if branch else "",
        "business_address": branch.address if branch else "",
        "business_phone": branch.phone if branch else "",
        "timezone": (branch.timezone if branch else "") or getattr(organization, "timezone", ""),
        "till_name": till.name if till else "",
        "receipt_pin": organization.receipt_pin if organization else "",
        "receipt_footer": organization.receipt_footer if organization else "",
    }


def build_receipt_context(sale) -> dict:
    """Everything a receipt says, read from persisted rows only."""
    items = list(sale.items.all())

    # Group tax per rate from the per-line snapshots. A dict keyed on
    # (name, percent) keeps groups in first-appearance order, which matches
    # the order the lines were rung up.
    tax_groups: dict[tuple[str, str], dict] = {}
    for item in items:
        percent = "" if item.tax_rate_percent is None else str(item.tax_rate_percent)
        key = (item.tax_rate_name, percent)
        group = tax_groups.setdefault(
            key,
            {
                "name": item.tax_rate_name or "No tax",
                "rate": item.tax_rate_percent,
                "net": Decimal("0.00"),
                "tax": Decimal("0.00"),
            },
        )
        group["net"] += item.subtotal
        group["tax"] += item.tax_amount

    details = sale.receipt_details
    if not details:
        # Older sales predate receipt settings. Never apply a new returns policy retroactively.
        organization = sale.organization or getattr(sale.cashier, "organization", None)
        details = receipt_details(organization, sale.branch, sale.till)
        details.update(receipt_pin="", receipt_footer="")

    return {
        **details,
        "cash_received": sale.cash_received,
        "register": details.get("register", {}),
        "salesperson": details.get("salesperson", ""),
        "earned": details.get("earned", 0),
        "balance": details.get("balance"),
        "status": sale.status,
        "sale_number": sale.sale_number,
        "created_at": sale.created_at,
        "cashier_name": sale.cashier.get_username(),
        "customer_name": sale.customer.name if sale.customer_id else "",
        "items": [
            {
                "name": item.product.name,
                "quantity": item.quantity,
                "unit_abbreviation": item.unit_abbreviation,
                "unit_price": item.unit_price,
                "line_total": item.subtotal + item.tax_amount,
            }
            for item in items
        ],
        "tax_groups": list(tax_groups.values()),
        "payments": [
            {
                "method": payment.method,
                "manual_confirmation": payment.is_manual_confirmation,
                "status": payment.status,
                "amount": payment.amount,
                "provider_reference": payment.provider_reference,
            }
            for payment in sale.payments.all()
        ],
        "subtotal": sum((item.subtotal for item in items), Decimal("0.00")),
        "tax_amount": sale.tax_amount,
        "total_amount": sale.total_amount,
        "discount_amount": sale.discount_amount,
    }


def _money(amount: Decimal) -> str:
    return f"{amount:.2f}"


def _number(value) -> str:
    return format(Decimal(value).normalize(), "f")


def _local_time(context):
    try:
        zone = ZoneInfo(context["timezone"])
    except (ValueError, ZoneInfoNotFoundError):
        zone = timezone.get_default_timezone()
    return timezone.localtime(context["created_at"], zone)


def _payment_rows(context):
    paid = Decimal("0.00")
    has_cash = False
    for payment in context["payments"]:
        label = payment["method"]
        if payment["manual_confirmation"]:
            label += " (staff-confirmed)"
        if payment["status"] == "COMPLETED":
            paid += payment["amount"]
            has_cash |= payment["method"] == "CASH"
        else:
            label += f" ({payment['status']})"
        if payment["provider_reference"]:
            label += f" (Ref: {payment['provider_reference']})"
        yield "payment", label, _money(payment["amount"])

    if context["status"] == "VOIDED" or any(
        payment["status"] == "REFUNDED" for payment in context["payments"]
    ):
        return
    total = context["total_amount"]
    if paid < total:
        yield "balance", "BALANCE DUE", _money(total - paid)
    elif has_cash:
        # Older sales and split tenders may have only the amount applied to the bill.
        received = context["cash_received"]
        if received is None and context.get("register"):
            received = Decimal(str(context["register"]["received"]))
            total = Decimal(str(context["register"]["cash"]))
        if received is not None:
            if received > total:
                yield "payment", "CASH RECEIVED", _money(received)
            yield "change", "CHANGE", _money(received - total)
    elif paid and paid == total:
        yield "change", "CHANGE", "0.00"


def receipt_rows(context):
    """One layout for HTML and fixed-width printers. Each row is (style, left, right)."""
    yield "double", "", ""
    yield "store", context["organization_name"].upper(), ""
    address = context["business_address"] or context["branch_name"]
    if address:
        yield "center", address, ""
    if context["business_phone"]:
        yield "center", f"Tel: {context['business_phone']}", ""
    if context["receipt_pin"]:
        yield "center", f"PIN: {context['receipt_pin']}", ""
    yield "rule", "", ""
    if context["status"] == "VOIDED":
        yield "store", "VOIDED", ""
    till = f"Till: {context['till_name']}" if context["till_name"] else ""
    yield "meta", f"Receipt #: {context['sale_number']}", till
    created = _local_time(context)
    yield "meta", f"Date: {created:%d/%m/%Y}", f"{created:%H:%M}"
    yield "meta", f"Cashier: {context['cashier_name']}", ""
    if context.get("salesperson"):
        yield "meta", f"Salesman: {context['salesperson']}", ""
    if context.get("balance") is not None:
        yield "meta", "POINTS USED", str(context["register"].get("points") or 0)
        yield "meta", "POINTS EARNED", str(context["earned"])
        yield "meta", "POINTS BALANCE", str(context["balance"])
    if context["customer_name"]:
        yield "meta", f"Customer: {context['customer_name']}", ""
    yield "rule", "", ""

    for item in context["items"]:
        unit = f" {item['unit_abbreviation']}" if item.get("unit_abbreviation") else ""
        label = f"{item['name']} x{_number(item['quantity'])}{unit}"
        yield "item", label, _money(item["line_total"])
    yield "rule", "", ""

    # Sale lines already include tax on the receipt. Keep the net subtotal and
    # per-band net figures in the shared context for the eTIMS invoice adapter.
    gross = sum((item["line_total"] for item in context["items"]), Decimal("0.00"))
    yield "subtotal", "SUBTOTAL", _money(gross + context["discount_amount"])
    if context["discount_amount"]:
        yield "discount", "DISCOUNT", _money(-context["discount_amount"])
    for group in context["tax_groups"]:
        label = group["name"]
        if group["rate"] is not None:
            label += f" ({_number(group['rate'])}% incl.)"
        yield "tax", label, _money(group["tax"])
    yield "total", "TOTAL", f"{context['currency']} {_money(context['total_amount'])}"
    yield from _payment_rows(context)
    yield "rule", "", ""
    yield "message", "Thank you for shopping with us!", ""
    if context["receipt_footer"]:
        yield "message", context["receipt_footer"], ""
    yield "double", "", ""


def _printable(value):
    # Keep user-supplied names and terms from introducing printer controls.
    return "".join(char if char.isprintable() else " " for char in value)


def render_thermal_receipt(context: dict, columns: int = DEFAULT_THERMAL_COLUMNS) -> str:
    """Wrap long names and references without ever clipping an amount or identifier."""
    lines = []
    for style, left, right in receipt_rows(context):
        if style in ("rule", "double"):
            lines.append(("-" if style == "rule" else "=") * columns)
            continue
        parts = wrap(_printable(left), columns, break_on_hyphens=False)
        if style in ("store", "center"):
            lines.extend(part.center(columns).rstrip() for part in parts)
            continue
        right = _printable(right)
        if right and parts and len(parts[-1]) + 1 + len(right) <= columns:
            parts[-1] = parts[-1].ljust(columns - len(right)) + right
        elif right:
            parts.extend(part.rjust(columns) for part in wrap(right, columns))
        lines.extend(parts)
    return "\n".join(lines) + "\n"
