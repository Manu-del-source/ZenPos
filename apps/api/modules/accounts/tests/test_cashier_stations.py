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
    required = admin_client.post(url, {**payload, "assigned_unit": None}, format="json")
    assert required.status_code == 400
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


@pytest.mark.parametrize("kind", ["RETAIL", "RESTAURANT"])
def test_floating_cashier_selects_till_when_opening_shift(
    admin_client, branch, kind, other_branch, product
):
    org = branch.organization
    org.business_type = "HYBRID"
    org.save(update_fields=["business_type"])
    unit = BusinessUnit.objects.create(
        branch=branch, organization=org, name="Counter", unit_type=kind, code="counter",
    )
    till_a = Till.objects.create(branch=branch, organization=org, name="Till A")
    till_b = Till.objects.create(branch=branch, organization=org, name="Till B")
    wrong = Till.objects.create(
        branch=other_branch, organization=other_branch.organization, name="Wrong"
    )
    inactive = Till.objects.create(
        branch=branch, organization=org, name="Inactive", is_active=False
    )
    payload = {
        "first_name": "Flo", "last_name": "Cashier", "username": "floating.cashier",
        "password": "Garden!56-Counter", "branch": branch.pk, "create_login": True,
        "role": Role.objects.get(name="CASHIER", organization__isnull=True).pk,
        "assigned_unit": unit.pk, "assigned_till": None,
    }
    response = admin_client.post("/api/v2/employees/", payload, format="json")
    assert response.status_code == 201, response.data
    employee = Employee.objects.get(pk=response.data["id"])
    client = APIClient()
    client.force_authenticate(employee.user)
    profile = client.get("/api/v2/auth/me/").data["cashier_station"]
    assert profile["restaurant"] == (kind == "RESTAURANT")
    assert profile["till"] is None
    response = client.get("/api/v2/tills/")
    rows = response.data if isinstance(response.data, list) else response.data["results"]
    assert str(till_a.pk) in {str(row["id"]) for row in rows}
    assert str(till_b.pk) in {str(row["id"]) for row in rows}
    assert str(wrong.pk) not in {str(row["id"]) for row in rows}

    def open_at(till):
        return client.post(
            "/api/v2/cash-sessions/open/",
            {"till": till.pk, "opening_cash": "0.00"}, format="json",
        )

    assert open_at(wrong).status_code == 403
    assert open_at(inactive).status_code == 403
    opened = open_at(till_a)
    assert opened.status_code == 201, opened.data
    assert open_at(till_b).status_code == 400
    if kind == "RETAIL":
        sale = {
            "branch": branch.pk, "business_unit": unit.pk, "till": till_a.pk,
            "items": [{"product": product.pk, "quantity": "1"}],
            "payment_method": "CASH", "cash_received": "100.00",
        }
        denied = client.post("/api/v2/sales/", {**sale, "till": till_b.pk}, format="json")
        assert denied.status_code == 400
        posted = client.post("/api/v2/sales/", sale, format="json")
        assert posted.status_code == 201, posted.data
    closed = client.post(
        f"/api/v2/cash-sessions/{opened.data['id']}/close/",
        {"counted_cash": "100.00" if kind == "RETAIL" else "0.00"}, format="json",
    )
    assert closed.status_code == 200, closed.data
    switched = open_at(till_b)
    assert switched.status_code == 201, switched.data
    # A fixed assignment can be removed only after the current shift is closed.
    assert client.post(
        f"/api/v2/cash-sessions/{switched.data['id']}/close/",
        {"counted_cash": "0.00"}, format="json",
    ).status_code == 200
    employee_url = f"/api/v2/employees/{employee.pk}/"
    fixed = admin_client.patch(employee_url, {"assigned_till": till_a.pk}, format="json")
    assert fixed.status_code == 200, fixed.data
    flexible = admin_client.patch(employee_url, {"assigned_till": None}, format="json")
    assert flexible.status_code == 200, flexible.data
    assert open_at(till_b).status_code == 201
