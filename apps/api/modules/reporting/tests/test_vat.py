from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile

import pytest
from django.utils import timezone

from modules.accounts.models import UserBranchAccess
from modules.catalog.models import TaxRate
from modules.etims.services import issue_invoice_for_sale
from modules.reporting.vat import category
from modules.sales.models import Sale

pytestmark = pytest.mark.django_db
URL = "/api/v2/analytics/vat/"
PROFILE = "/api/v2/analytics/tax_profile/"


def test_vat(
    authenticated_client,
    supervisor,
    organization,
    make_product,
    admin_user,
    branch,
    other_branch,
):
    rate = TaxRate.objects.create(organization=organization, name="VAT", rate=16, is_inclusive=True)
    product = make_product(price=Decimal("116.00"), tax_rate=rate)
    sale = authenticated_client.post(
        "/api/v2/sales/",
        {
            "branch": str(branch.pk),
            "payment_method": "CASH",
            "items": [{"product": product.pk, "quantity": 2}],
        },
        format="json",
    ).data
    params = {"date": timezone.localdate().isoformat(), "interval": "day", "branch": str(branch.pk)}
    assert authenticated_client.get(URL, params).status_code == 403
    ret = authenticated_client.post(
        f"/api/v2/sales/{sale['id']}/returns/",
        {
            "reason": "CUSTOMER_CHANGE",
            "refund_method": "CASH",
            "lines": [{"sale_item": sale["items"][0]["id"], "quantity": 1, "restock": True}],
        },
        format="json",
    )
    authenticated_client.force_authenticate(user=supervisor)
    assert (
        authenticated_client.post(f"/api/v2/returns/{ret.data['id']}/complete/").status_code == 200
    )
    admin_client = authenticated_client
    admin_client.force_authenticate(user=admin_user)
    rate.rate = 8
    rate.save()
    result = admin_client.get(URL, params)
    assert result.status_code == 200, result.data
    assert result.data["documents"][0]["uin"] is None
    invoice = issue_invoice_for_sale(sale=Sale.objects.get(pk=sale["id"]))
    doc = admin_client.get(URL, params).data["documents"][0]
    assert doc["submission_status"] == "LOCAL" and not doc["uin"] and not doc["verification_qr"]
    invoice.submission_status = "ACCEPTED"
    invoice.uin = "fixture"
    invoice.verification_qr = "fixture-qr"
    invoice.save()
    doc = admin_client.get(URL, params).data["documents"][0]
    assert doc["uin"] == "fixture" and doc["verification_qr"] == "fixture-qr"
    row = result.data["rows"][0]
    assert (row["sales"], row["collected"], row["refunded"], row["net"]) == (200, 32, 16, 16)
    assert admin_client.get(URL, {**params, "branch": str(other_branch.pk)}).data["rows"] == []
    params["interval"] = "month"
    assert admin_client.get(URL, params).data["rows"] == [row]
    assert b"Standard-rated" in admin_client.get(URL, {**params, "export": "csv"}).content
    book = admin_client.get(URL, {**params, "export": "xlsx"})
    assert b"Standard-rated" in ZipFile(BytesIO(book.content)).read("xl/worksheets/sheet1.xml")


def test_profile(api_client, make_user, organization, branch, other_branch):
    user = make_user("books", role="ACCOUNTANT")
    api_client.force_authenticate(user=user)
    payload = {"tax_pin": "P000000000A", "vat_registered": True}
    assert api_client.post(PROFILE, payload, format="json").status_code == 200
    organization.refresh_from_db()
    assert organization.tax_pin == payload["tax_pin"]
    assert not organization.receipt_pin
    UserBranchAccess.objects.create(user=user, branch=branch)
    assert api_client.post(PROFILE, payload, format="json").status_code == 403
    assert (
        api_client.get(
            URL, {"interval": "day", "date": "2026-01-01", "branch": str(other_branch.pk)}
        ).status_code
        == 403
    )


def test_classification():
    assert category("Exempt", 0) == "Exempt"
    assert category("Zero-rated", 0) == "Zero-rated"
    assert category("Unknown", 0) == "Unclassified"
    assert category("", None) == "Unclassified"
