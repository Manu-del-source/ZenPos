import pytest
from rest_framework.test import APIClient

from modules.accounts.models import Employee, Role
from modules.branches.models import Till
from modules.organizations.models import BusinessUnit

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("kind", ["RETAIL", "RESTAURANT"])
def test_cashier_assignment(admin_client, branch, kind):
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
    change = admin_client.patch(
        f"{url}{employee.pk}/", {"assigned_till": other.pk}, format="json",
    )
    assert change.status_code == 400
