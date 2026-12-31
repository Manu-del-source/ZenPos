"""Tests for receipt rendering: HTML reprint and thermal text.

Receipts must render recorded truth — computed totals, per-rate tax groups and
the payment rows — and must respect the tenant boundary.
"""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from modules.catalog.models import TaxRate
from modules.payments.models import Payment
from modules.sales.models import Sale
from modules.sales.receipts import build_receipt_context, render_thermal_receipt

SALES_URL = "/api/v2/sales/"
RECEIPT_URL = "/api/v2/sales/{id}/receipt/"


def create_sale_via_api(client, product, *, sale_number="SALE-R1", quantity=2):
    return client.post(
        SALES_URL,
        {
            "sale_number": sale_number,
            "payment_method": "CASH",
            "items": [{"product": product.id, "quantity": quantity}],
        },
        format="json",
    )


@pytest.mark.django_db
class TestReceiptHtml:
    def test_receipt_shows_computed_totals(self, authenticated_client, product):
        created = create_sale_via_api(authenticated_client, product)
        assert created.status_code == 201, created.data
        sale = Sale.objects.get()

        response = authenticated_client.get(RECEIPT_URL.format(id=sale.id))

        assert response.status_code == 200
        body = response.content.decode()
        assert sale.sale_number in body
        assert "200.00" in body  # 2 x 100.00, no tax band
        assert "TOTAL" in body

    def test_receipt_supports_58mm_thermal_paper(self, authenticated_client, product):
        created = create_sale_via_api(authenticated_client, product)
        assert created.status_code == 201, created.data
        sale = Sale.objects.get()

        response = authenticated_client.get(
            RECEIPT_URL.format(id=sale.id) + "?paper=58mm"
        )

        assert response.status_code == 200
        body = response.content.decode()
        assert "@page { size: 58mm auto; margin: 0; }" in body
        assert "width: 58mm;" in body
        assert sale.sale_number in body

    def test_receipt_groups_tax_per_rate(
        self, authenticated_client, organization, make_product
    ):
        vat = TaxRate.objects.create(
            organization=organization, name="VAT", rate=Decimal("16.00"), is_inclusive=True
        )
        standard = make_product(price=Decimal("116.00"), tax_rate=vat)
        zero_rated = make_product(name="Brown Bread", price=Decimal("50.00"))
        authenticated_client.post(
            SALES_URL,
            {
                "sale_number": "SALE-TAXGROUP",
                "payment_method": "CASH",
                "items": [
                    {"product": standard.id, "quantity": 1},
                    {"product": zero_rated.id, "quantity": 1},
                ],
            },
            format="json",
        )
        sale = Sale.objects.get()

        response = authenticated_client.get(RECEIPT_URL.format(id=sale.id))

        assert response.status_code == 200
        body = response.content.decode()
        # Tax is already included in the displayed line totals.
        assert "VAT (16% incl.)" in body
        assert "16.00" in body
        assert "No tax" in body
        assert "166.00" in body
        assert build_receipt_context(sale)["subtotal"] == Decimal("150.00")

    def test_cash_reprint_preserves_tender_store_and_terms(
        self, authenticated_client, organization, branch, till, product
    ):
        organization.receipt_pin = "P051234567X"
        organization.receipt_footer = "Returns within 7 days with receipt."
        organization.save()
        branch.address = "Main Street, Kimugul"
        branch.phone = "+254 700 000 000"
        branch.save()
        response = authenticated_client.post(
            SALES_URL,
            {
                "payment_method": "CASH",
                "till": str(till.pk),
                "cash_received": "500.00",
                "items": [{"product": product.id, "quantity": 2}],
            },
            format="json",
        )
        assert response.status_code == 201, response.data
        sale = Sale.objects.get()
        assert sale.payments.get().amount == Decimal("200.00")
        assert sale.cash_received == Decimal("500.00")
        Sale.objects.filter(pk=sale.pk).update(created_at=datetime(2026, 12, 21, 15, 5, tzinfo=UTC))
        organization.receipt_pin = ""
        organization.receipt_footer = "New terms"
        organization.save()
        branch.address = "New street"
        branch.timezone = "UTC"
        branch.save()
        till.name = "Other register"
        till.save()
        url = RECEIPT_URL.format(id=sale.pk)
        for query in ("?paper=58mm", "?paper=80mm", "?paper=a4", "?output=thermal&width=58"):
            body = authenticated_client.get(url + query).content.decode()
            for field in (
                "ZENPOS DEMO STORE",
                "Main Street, Kimugul",
                "Tel: +254 700 000 000",
                "PIN: P051234567X",
                "Receipt #:",
                sale.sale_number,
                "Till: Till 1",
                "Date: 21/12/2026",
                "18:05",
                "Cashier: cashier1",
                "Milk 1L x2",
                "KES 200.00",
                "CASH RECEIVED",
                "500.00",
                "CHANGE",
                "300.00",
                "Returns within 7 days",
            ):
                assert field in body
            assert "New terms" not in body
            assert "New street" not in body

    def test_mpesa_inclusive_receipt_and_pending_payment(
        self, authenticated_client, organization, make_product
    ):
        vat = TaxRate.objects.create(
            organization=organization, name="VAT", rate=Decimal("16.00"), is_inclusive=True
        )
        product = make_product(name="Milk", price=Decimal("360.00"), tax_rate=vat)
        response = authenticated_client.post(
            SALES_URL,
            {"payment_method": "MPESA", "items": [{"product": product.id, "quantity": 2}]},
            format="json",
        )
        assert response.status_code == 201, response.data
        sale = Sale.objects.get()
        payment = Payment.objects.create(
            sale=sale, method=Payment.Method.MPESA, amount=sale.total_amount
        )
        url = RECEIPT_URL.format(id=sale.pk)
        pending = authenticated_client.get(url).content.decode()
        assert "MPESA (PENDING)" in pending and "BALANCE DUE" in pending
        assert "CHANGE" not in pending
        payment.status = Payment.Status.COMPLETED
        payment.provider_reference = "QKL98XYZ12"
        payment.save()
        text = authenticated_client.get(url + "?output=thermal").content.decode()
        rows = [" ".join(row.split()) for row in text.splitlines()]
        assert "Milk x2 720.00" in rows
        assert "SUBTOTAL 720.00" in rows
        assert "VAT (16% incl.) 99.31" in rows
        assert "TOTAL KES 720.00" in rows
        assert "MPESA (Ref: QKL98XYZ12) 720.00" in rows
        assert "CHANGE 0.00" in rows
        assert "PIN:" not in text
        assert "7 days" not in text
        assert "BALANCE DUE" not in text

        payment.status = Payment.Status.REFUNDED
        payment.save()
        refunded = authenticated_client.get(url).content.decode()
        assert "MPESA (REFUNDED)" in refunded
        assert "CHANGE" not in refunded and "BALANCE DUE" not in refunded

    def test_receipt_shows_the_provider_reference_for_mpesa(
        self, authenticated_client, product, cashier
    ):
        created = create_sale_via_api(authenticated_client, product)
        assert created.status_code == 201, created.data
        sale = Sale.objects.get()

        Payment.objects.create(
            sale=sale,
            method=Payment.Method.MPESA,
            amount=sale.total_amount,
            status=Payment.Status.COMPLETED,
            provider_reference="QK71HLN2X9",
        )

        response = authenticated_client.get(RECEIPT_URL.format(id=sale.id))

        assert response.status_code == 200
        assert "QK71HLN2X9" in response.content.decode()

    def test_another_organizations_receipt_is_a_404(self, authenticated_client, rival_user):
        sale = Sale.objects.create(
            sale_number="RIVAL-R1",
            cashier=rival_user,
            total_amount=Decimal("10.00"),
            tax_amount=Decimal("0.00"),
            payment_method=Sale.PaymentMethod.CASH,
        )

        response = authenticated_client.get(RECEIPT_URL.format(id=sale.id))

        assert response.status_code == 404

    def test_thermal_format_serves_plain_text_within_column_width(
        self, authenticated_client, product
    ):
        created = create_sale_via_api(authenticated_client, product)
        assert created.status_code == 201, created.data
        sale = Sale.objects.get()

        response = authenticated_client.get(
            RECEIPT_URL.format(id=sale.id) + "?output=thermal"
        )

        assert response.status_code == 200
        assert response["Content-Type"].startswith("text/plain")
        lines = response.content.decode().splitlines()
        assert all(len(line) <= 42 for line in lines)
        assert "TOTAL" in "\n".join(lines)


@pytest.mark.django_db
class TestThermalRenderer:
    def make_sale(self, cashier, product):
        return Sale.objects.create(
            sale_number="SALE-THERMAL",
            cashier=cashier,
            total_amount=Decimal("200.00"),
            tax_amount=Decimal("0.00"),
            payment_method=Sale.PaymentMethod.CASH,
        )

    def test_money_is_right_aligned_at_the_column_edge(self, product, cashier):
        sale = self.make_sale(cashier, product)
        context = build_receipt_context(sale)

        text = render_thermal_receipt(context, columns=42)

        total_line = next(line for line in text.splitlines() if line.startswith("TOTAL "))
        assert total_line.endswith("200.00")
        assert len(total_line) == 42

    @pytest.mark.parametrize("width", [32, 42, 48])
    def test_long_values_wrap_without_clipping_or_printer_commands(self, product, cashier, width):
        sale = self.make_sale(cashier, product)
        context = build_receipt_context(sale)
        context["items"] = [
            {
                "name": "A very long product name with a control character\x1b and a suffix",
                "quantity": Decimal("1.250"),
                "unit_abbreviation": "kg",
                "unit_price": Decimal("1.00"),
                "line_total": Decimal("12345678.90"),
            }
        ]
        context["payments"] = [
            {
                "method": "MPESA",
                "manual_confirmation": True,
                "amount": Decimal("200.00"),
                "provider_reference": "QKL98XYZ12",
                "status": "COMPLETED",
            }
        ]
        text = render_thermal_receipt(context, columns=width)
        assert all(len(line) <= width for line in text.splitlines())
        assert "\x1b" not in text
        assert "suffix x1.25 kg" in " ".join(text.split())
        assert "12345678.90" in text
        assert "staff-confirmed" in text and "QKL98XYZ12" in text


@pytest.mark.django_db
def test_register_reprint(authenticated_client, product, cashier, make_user):
    from modules.core.models import AuditLog

    client = authenticated_client
    assert create_sale_via_api(client, product).status_code == 201
    sale = Sale.objects.get()
    sale.payments.all().update(status=Payment.Status.FAILED)
    url = f"{SALES_URL}{sale.pk}/reprint/"
    listing = f"{SALES_URL}reprints/?number={sale.sale_number}"
    assert client.post(url).status_code == 400
    assert client.get(listing).data == []
    Payment.objects.create(
        sale=sale,
        method=Payment.Method.CASH,
        amount=sale.total_amount,
        status=Payment.Status.COMPLETED,
    )
    assert client.get(listing).data[0]["sale_number"] == sale.sale_number
    client.force_authenticate(user=make_user("other", role="CASHIER"))
    assert client.get(listing).data == []
    assert client.post(url).status_code == 404
    assert client.get(RECEIPT_URL.format(id=sale.pk)).status_code == 404
    client.force_authenticate(user=cashier)
    count = Payment.objects.count()
    response = client.post(url, {"width": "58"}, format="json")
    assert response.status_code == 200, response.data
    assert response.data["text"].startswith("DUPLICATE RECEIPT\n")
    assert sale.sale_number in response.data["text"]
    assert Payment.objects.count() == count
    assert Sale.objects.count() == 1
    assert AuditLog.objects.get(action="sale.reprint_requested").actor == cashier
    client.force_authenticate(user=make_user("boss", role="MANAGER"))
    assert client.post(url).status_code == 200
