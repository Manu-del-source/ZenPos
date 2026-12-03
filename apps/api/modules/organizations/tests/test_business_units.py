import pytest

from modules.organizations.models import BusinessUnit, Organization

pytestmark = pytest.mark.django_db

BUSINESS_UNITS_URL = "/api/v2/business-units/"
PLATFORM_ORGS_URL = "/api/v2/platform/organizations/"

HYBRID_PAYLOAD = {
    "name": "Market and Kitchen Ltd",
    "branch_name": "Nairobi",
    "branch_code": "NRB-001",
    "admin_username": "market-kitchen-admin",
    "admin_email": "owner@market-kitchen.example",
    "business_type": "HYBRID",
}


class TestBusinessUnitOnboarding:
    def test_hybrid_onboarding_creates_retail_and_restaurant_units(self, platform_client):
        response = platform_client.post(PLATFORM_ORGS_URL, HYBRID_PAYLOAD, format="json")

        assert response.status_code == 201, response.data
        organization = Organization.objects.get(slug="market-and-kitchen-ltd")
        assert organization.business_type == Organization.BusinessType.HYBRID
        branch = organization.branches.get(code="NRB-001")
        units = list(
            BusinessUnit.objects.filter(branch=branch).order_by("unit_type").values_list(
                "name", "unit_type"
            )
        )
        assert units == [
            ("Restaurant", BusinessUnit.UnitType.RESTAURANT),
            ("Supermarket", BusinessUnit.UnitType.RETAIL),
        ]

    def test_restaurant_onboarding_creates_only_a_restaurant_unit(self, platform_client):
        payload = {**HYBRID_PAYLOAD, "business_type": "RESTAURANT"}
        response = platform_client.post(PLATFORM_ORGS_URL, payload, format="json")

        assert response.status_code == 201, response.data
        organization = Organization.objects.get(slug="market-and-kitchen-ltd")
        assert list(organization.business_units.values_list("unit_type", flat=True)) == [
            BusinessUnit.UnitType.RESTAURANT
        ]

    def test_new_hybrid_branch_gets_both_default_units(self, admin_client, organization):
        organization.business_type = Organization.BusinessType.HYBRID
        organization.save(update_fields=["business_type", "updated_at"])
        from modules.branches.models import Branch

        branch = Branch.objects.create(
            organization=organization, name="Second branch", code="BR-002"
        )
        assert set(branch.business_units.values_list("unit_type", flat=True)) == {
            BusinessUnit.UnitType.RETAIL,
            BusinessUnit.UnitType.RESTAURANT,
        }


class TestBusinessUnitAccess:
    def test_admin_can_list_only_their_organization_units(
        self, admin_client, organization, branch, other_organization, foreign_branch
    ):
        BusinessUnit.objects.create(
            organization=organization,
            branch=branch,
            name="Retail",
            code="retail",
            unit_type=BusinessUnit.UnitType.RETAIL,
        )
        BusinessUnit.objects.create(
            organization=other_organization,
            branch=foreign_branch,
            name="Rival Retail",
            code="retail",
            unit_type=BusinessUnit.UnitType.RETAIL,
        )
        response = admin_client.get(BUSINESS_UNITS_URL)

        assert response.status_code == 200, response.data
        assert response.data["count"] == 1
        assert response.data["results"][0]["organization"] == str(organization.id)

    def test_retail_business_cannot_create_a_restaurant_unit(
        self, admin_client, organization, branch
    ):
        response = admin_client.post(
            BUSINESS_UNITS_URL,
            {
                "branch": str(branch.id),
                "name": "Restaurant",
                "code": "restaurant",
                "unit_type": "RESTAURANT",
            },
            format="json",
        )

        assert response.status_code == 400
        assert "unit_type" in response.data

    def test_admin_can_create_a_second_retail_unit(self, admin_client, organization, branch):
        response = admin_client.post(
            BUSINESS_UNITS_URL,
            {
                "branch": str(branch.id),
                "name": "Bakery",
                "code": "bakery",
                "unit_type": "BAKERY",
            },
            format="json",
        )

        assert response.status_code == 201, response.data
        assert BusinessUnit.objects.filter(
            organization=organization, branch=branch, code="bakery"
        ).exists()
