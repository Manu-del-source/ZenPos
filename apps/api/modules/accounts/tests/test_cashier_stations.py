import pytest
from rest_framework.test import APIClient

from modules.accounts.models import Employee, Role
from modules.branches.models import Till
from modules.organizations.models import BusinessUnit

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("kind", ["RETAIL", "RESTAURANT"])
def test_cashier_assignment(admin_client, branch, kind, product, other_branch):
    org = branch.organization
    org.business_type = "HYBRID"
    org.save(update_fields=["business_type"])
    unit = BusinessUnit.objects.create(
        branch=branch, organization=org, name="Counter", unit_type=kind, code="counter",
    )
    till = Till.objects.create(branch=branch, organization=org, name="Till A")
    other = Till.objects.create(branch=branch, organization=org, name="Till B")
    payload = {
        "first_name": "Jane", "last_name": "Demo", "username": "station.jane",
        "password": "Garden!56-Counter", "branch": branch.pk, "create_login": True,
        "role": Role.objects.get(name="CASHIER", organization__isnull=True).pk,
        "assigned_unit": unit.pk,
    }
    url = "/api/v2/employees/"
    assert admin_client.post(url, payload, format="json").status_code == 400
    wrong = Till.objects.create(branch=other_branch, organization=org, name="Other branch")
    payload["assigned_till"] = wrong.pk
    assert admin_client.post(url, payload, format="json").status_code == 400
    payload["assigned_till"] = till.pk
    response = admin_client.post(url, payload, format="json")
    assert response.status_code == 201, response.data
    employee = Employee.objects.get(pk=response.data["id"])
    client = APIClient()
    client.force_authenticate(employee.user)
    profile = client.get("/api/v2/auth/me/").data["cashier_station"]
    assert profile["restaurant"] == (kind == "RESTAURANT")
    assert profile["till"] == str(till.pk)
    for path, expected in (("tills", till), ("business-units", unit)):
        result = client.get(f"/api/v2/{path}/")
        assert result.status_code == 200, result.data
        rows = result.data if isinstance(result.data, list) else result.data["results"]
        assert [str(row["id"]) for row in rows] == [str(expected.pk)]
    shift = "/api/v2/cash-sessions/open/"
    body = {"till": other.pk, "opening_cash": "0.00"}
    assert client.post(shift, body, format="json").status_code == 403
    body["till"] = till.pk
    opened = client.post(shift, body, format="json")
    assert opened.status_code == 201, opened.data
    alternate = BusinessUnit.objects.create(
        branch=branch, organization=org, name="Other", unit_type="RETAIL", code="other",
    )
    conflict = admin_client.post(
        url, {**payload, "username": "second.cashier", "assigned_unit": alternate.pk},
        format="json",
    )
    assert conflict.status_code == 400, conflict.data
    assert "assigned_till" in conflict.data
    sale = {
        "branch": branch.pk, "business_unit": unit.pk, "till": till.pk,
        "items": [{"product": product.pk, "quantity": "1"}],
        "payment_method": "CASH", "cash_received": "100.00",
    }
    for mismatch in ({"business_unit": alternate.pk}, {"till": other.pk}, {"till": None}):
        failed = client.post("/api/v2/sales/", {**sale, **mismatch}, format="json")
        assert failed.status_code == 400, failed.data
    posted = client.post("/api/v2/sales/", sale, format="json")
    # Restaurant cashiers must settle an order, never ring a retail basket.
    assert posted.status_code == (201 if kind == "RETAIL" else 400), posted.data
    change = admin_client.patch(
        f"{url}{employee.pk}/", {"assigned_till": other.pk}, format="json",
    )
    assert change.status_code == 400
