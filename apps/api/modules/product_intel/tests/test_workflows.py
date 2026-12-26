from decimal import Decimal
from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from modules.accounts.models import Permission, Role, RolePermission, UserBranchAccess, UserRole
from modules.catalog.models import Product
from modules.inventory.models import BranchStock, InventoryMovement
from modules.product_intel.lookup import settings_for
from modules.product_intel.models import (
    ProductRegistrationRecord,
    ProductSkuRegistry,
    ReceiptScanRecord,
    RegistrationBatch,
    SharedCatalogEntry,
)
from modules.product_intel.providers.base import LookupResult, ProviderUnavailable
from modules.purchasing.models import GoodsReceivedNote

pytestmark = pytest.mark.django_db

LOOKUP_URL = "/api/v2/product-intel/lookup/"
REGISTER_URL = "/api/v2/product-intel/register/"
BATCH_URL = "/api/v2/product-intel/batches/"
RECEIVING_URL = "/api/v2/product-intel/receiving/scan/"
CONFIRM_URL = "/api/v2/product-intel/receiving/confirm/"


def registration_payload(barcode="4006381333931", **overrides):
    payload = {
        "barcode": barcode,
        "barcode_format": "EAN_13",
        "name": "New scan product",
        "price": "150.00",
        "cost_price": "100.00",
        "opening_quantity": "0",
    }
    payload.update(overrides)
    return payload


def test_existing_lookup_previews_stock_without_moving_it(inventory_client, scan_product, branch):
    before = scan_product.stock_level
    response = inventory_client.post(
        LOOKUP_URL,
        {"barcode": "4006381333931", "branch": str(branch.pk)},
        format="json",
    )
    assert response.status_code == 200, response.data
    assert response.data["status"] == "existing"
    assert response.data["product"]["id"] == str(scan_product.pk)
    assert response.data["product"]["price"] == "120.00"
    assert response.data["stock_changed"] is False
    scan_product.refresh_from_db()
    assert scan_product.stock_level == before
    assert not InventoryMovement.objects.exists()


def test_product_viewer_gets_no_cost_or_unscoped_branch_stock(
    api_client, make_user, organization, branch, scan_product
):
    viewer = make_user("product-viewer", role=None)
    role = Role.objects.create(organization=organization, name="PRODUCT_VIEWER")
    RolePermission.objects.create(
        role=role, permission=Permission.objects.get(code="products.view")
    )
    UserRole.objects.create(user=viewer, role=role, branch=branch)
    UserBranchAccess.objects.create(user=viewer, branch=branch)
    api_client.force_authenticate(user=viewer)

    missing_branch = api_client.post(
        LOOKUP_URL, {"barcode": "4006381333931", "barcode_format": "EAN_13"}, format="json"
    )
    assert missing_branch.status_code == 400
    response = api_client.post(
        LOOKUP_URL,
        {"barcode": "4006381333931", "barcode_format": "EAN_13", "branch": str(branch.pk)},
        format="json",
    )
    assert response.status_code == 200, response.data
    assert "cost_price" not in response.data["product"]
    assert response.data["receiving"] == {
        "pending_receipts": [],
        "recent_receipts": [],
        "open_purchase_orders": [],
    }


def test_unknown_lookup_never_invents_commercial_values(
    inventory_client, organization, monkeypatch
):
    settings = settings_for(organization)
    settings.external_lookup_enabled = True
    settings.save(update_fields=["external_lookup_enabled", "updated_at"])

    class Provider:
        name = "fake_free_provider"
        enabled = True
        attribution = "Fake Free Contributors"

        def lookup(self, barcode):
            return LookupResult(
                name="Provider name",
                brand="Provider brand",
                pack_size="250g",
                provider=self.name,
                attribution=self.attribution,
                extra={"price": "0.01", "stock": 99999},
            )

    monkeypatch.setattr(
        "modules.product_intel.lookup.default_providers", lambda **kwargs: [Provider()]
    )
    response = inventory_client.post(
        LOOKUP_URL, {"barcode": "4006381333931", "barcode_format": "EAN_13"}, format="json"
    )
    assert response.status_code == 200, response.data
    assert response.data["status"] == "new"
    assert response.data["suggestion"]["name"] == "Provider name"
    assert response.data["suggestion"]["price"] is None
    assert response.data["suggestion"]["cost_price"] is None
    assert response.data["suggestion"]["opening_quantity"] is None
    assert response.data["attribution"] == "Fake Free Contributors"
    assert response.data["provider"] == "fake_free_provider"
    assert "stock" not in response.data["suggestion"]


def test_provider_failure_leaves_manual_registration_available(
    inventory_client, organization, monkeypatch
):
    settings = settings_for(organization)
    settings.external_lookup_enabled = True
    settings.save(update_fields=["external_lookup_enabled", "updated_at"])

    class BrokenProvider:
        name = "broken"
        enabled = True

        def lookup(self, barcode):
            raise ProviderUnavailable("timeout")

    monkeypatch.setattr(
        "modules.product_intel.lookup.default_providers", lambda **kwargs: [BrokenProvider()]
    )
    response = inventory_client.post(
        LOOKUP_URL, {"barcode": "4006381333931", "barcode_format": "EAN_13"}, format="json"
    )
    assert response.status_code == 200
    assert response.data["status"] == "new"
    assert response.data["registration_required"] is True
    assert response.data["warnings"]

    created = inventory_client.post(REGISTER_URL, registration_payload(), format="json")
    assert created.status_code == 201, created.data


def test_registration_is_idempotent_and_opening_stock_uses_ledger(
    inventory_client, organization, branch
):
    key = str(uuid4())
    payload = registration_payload(
        name="Ledger product", opening_quantity="2.500", branch=str(branch.pk), client_key=key
    )
    first = inventory_client.post(REGISTER_URL, payload, format="json")
    assert first.status_code == 201, first.data
    product = Product.objects.get(pk=first.data["id"])
    assert BranchStock.objects.get(product=product, branch=branch).quantity == Decimal("2.500")
    assert product.sku.startswith("LED-")
    assert ProductSkuRegistry.objects.filter(product=product, sku=product.sku).exists()
    assert ProductRegistrationRecord.objects.filter(product=product, client_key=key).exists()
    movement = InventoryMovement.objects.get(product=product)
    assert movement.movement_type == InventoryMovement.MovementType.OPENING_BALANCE
    assert movement.quantity == Decimal("2.500")

    second = inventory_client.post(REGISTER_URL, payload, format="json")
    assert second.status_code == 200, second.data
    assert second.data["id"] == str(product.pk)
    assert second.data["idempotent"] is True
    assert second.data["stock_changed"] is False
    product.refresh_from_db()
    assert BranchStock.objects.get(product=product, branch=branch).quantity == Decimal("2.500")
    assert InventoryMovement.objects.filter(product=product).count() == 1


def test_duplicate_barcode_and_invalid_check_digit_are_refused(inventory_client):
    payload = registration_payload(client_key=str(uuid4()))
    created = inventory_client.post(REGISTER_URL, payload, format="json")
    assert created.status_code == 201
    duplicate = inventory_client.post(
        REGISTER_URL, registration_payload(client_key=str(uuid4())), format="json"
    )
    assert duplicate.status_code == 409
    assert duplicate.data["product"]["id"] == created.data["id"]
    assert set(duplicate.data["product"]) == {"id", "name", "sku", "barcodes"}
    assert duplicate.data["stock_changed"] is False
    invalid = inventory_client.post(
        REGISTER_URL,
        registration_payload(barcode="4006381333932", client_key=str(uuid4())),
        format="json",
    )
    assert invalid.status_code == 400


def test_manual_sku_is_stable_and_selling_below_cost_warns(inventory_client):
    response = inventory_client.post(
        REGISTER_URL,
        registration_payload(
            name="Margin product",
            sku="my-manual-sku",
            price="50.00",
            cost_price="80.00",
            client_key=str(uuid4()),
        ),
        format="json",
    )
    assert response.status_code == 201, response.data
    assert response.data["sku"] == "MY-MANUAL-SKU"
    assert any("below cost" in warning for warning in response.data["warnings"])
    product = Product.objects.get(pk=response.data["id"])
    product.name = "Renamed without changing identity"
    product.save(update_fields=["name", "updated_at"])
    assert product.sku == "MY-MANUAL-SKU"


def test_cashier_cannot_use_inventory_registration(api_client, cashier):
    api_client.force_authenticate(user=cashier)
    response = api_client.post(REGISTER_URL, registration_payload(), format="json")
    assert response.status_code == 403


def test_branch_limited_creator_cannot_omit_or_cross_its_branch(
    api_client, make_user, organization, branch, other_branch
):
    user = make_user("branch-product-creator", role=None)
    role = Role.objects.create(organization=organization, name="BRANCH_PRODUCT_CREATOR")
    RolePermission.objects.create(
        role=role, permission=Permission.objects.get(code="products.create")
    )
    UserRole.objects.create(user=user, role=role, branch=branch)
    UserBranchAccess.objects.create(user=user, branch=branch)
    api_client.force_authenticate(user=user)

    unscoped = api_client.post(
        REGISTER_URL, registration_payload(client_key=str(uuid4())), format="json"
    )
    assert unscoped.status_code == 403
    crossed = api_client.post(
        REGISTER_URL,
        registration_payload(branch=str(other_branch.pk), client_key=str(uuid4())),
        format="json",
    )
    assert crossed.status_code == 403
    unscoped_batch = api_client.post(
        BATCH_URL, {"client_key": str(uuid4())}, format="json"
    )
    assert unscoped_batch.status_code == 403
    assert not Product.objects.exists()
    assert not RegistrationBatch.objects.exists()

    allowed_payload = registration_payload(
        branch=str(branch.pk), client_key=str(uuid4())
    )
    allowed = api_client.post(REGISTER_URL, allowed_payload, format="json")
    assert allowed.status_code == 201, allowed.data

    # Keep a products.create grant at the other branch so the view-level
    # "has this permission anywhere" check still passes. The service must
    # reauthorize the original branch before returning the idempotent replay.
    UserRole.objects.create(user=user, role=role, branch=other_branch)
    UserBranchAccess.objects.create(user=user, branch=other_branch)
    UserRole.objects.filter(user=user, branch=branch).delete()
    UserBranchAccess.objects.filter(user=user, branch=branch).delete()
    replay = api_client.post(REGISTER_URL, allowed_payload, format="json")
    assert replay.status_code == 403
    assert Product.objects.count() == 1


def test_bulk_draft_recovery_confirmation_and_retry(inventory_client, branch):
    batch_key = str(uuid4())
    created = inventory_client.post(
        BATCH_URL,
        {"client_key": batch_key, "branch": str(branch.pk), "notes": "Morning delivery"},
        format="json",
    )
    assert created.status_code == 201, created.data
    batch_id = created.data["id"]
    item_key = str(uuid4())
    item = inventory_client.post(
        f"{BATCH_URL}{batch_id}/items/",
        {
            "client_item_id": item_key,
            "barcode": "4006381333931",
            "payload": registration_payload(name="Bulk product", price="40.00", cost_price="50.00"),
        },
        format="json",
    )
    assert item.status_code == 201, item.data
    assert any("below cost" in warning for warning in item.data["warnings"])

    recovered = inventory_client.get(f"{BATCH_URL}{batch_id}/")
    assert recovered.status_code == 200
    assert recovered.data["items"][0]["barcode"] == "4006381333931"
    confirmed = inventory_client.post(f"{BATCH_URL}{batch_id}/confirm/", {}, format="json")
    assert confirmed.status_code == 200, confirmed.data
    assert confirmed.data["status"] == "CONFIRMED"
    product = Product.objects.get(name="Bulk product")
    assert product.sku
    assert InventoryMovement.objects.filter(product=product).count() == 0

    retry = inventory_client.post(f"{BATCH_URL}{batch_id}/confirm/", {}, format="json")
    assert retry.status_code == 200
    assert retry.data["idempotent"] is True
    assert Product.objects.filter(name="Bulk product").count() == 1


def test_bulk_confirmation_is_all_or_nothing(inventory_client, branch):
    batch = inventory_client.post(
        BATCH_URL, {"client_key": str(uuid4()), "branch": str(branch.pk)}, format="json"
    ).data
    batch_id = batch["id"]
    valid = registration_payload(name="Valid bulk row")
    inventory_client.post(
        f"{BATCH_URL}{batch_id}/items/",
        {"client_item_id": str(uuid4()), "barcode": "4006381333931", "payload": valid},
        format="json",
    )
    inventory_client.post(
        f"{BATCH_URL}{batch_id}/items/",
        {
            "client_item_id": str(uuid4()),
            "barcode": "036000291452",
            "payload": {"name": "Incomplete row"},
        },
        format="json",
    )
    response = inventory_client.post(f"{BATCH_URL}{batch_id}/confirm/", {}, format="json")
    assert response.status_code == 400
    assert not Product.objects.filter(name="Valid bulk row").exists()
    assert RegistrationBatch.objects.get(pk=batch_id).status == "DRAFT"


def receiving_payload(branch, supplier_row, **overrides):
    payload = {
        "branch": str(branch.pk),
        "supplier": str(supplier_row.pk) if supplier_row is not None else None,
        "barcode": "4006381333931",
        "barcode_format": "EAN_13",
        "pack_type": "CARTON",
        "scanned_quantity": "2",
        "units_per_pack": "6",
        "quantity_damaged": "1",
        "quantity_rejected": "1",
        "unit_cost": "10.00",
        "invoice_reference": "INV-100",
        "client_key": str(uuid4()),
    }
    payload.update(overrides)
    return payload


def test_non_po_receiving_conversion_discrepancies_and_idempotent_post(
    inventory_client, scan_product, branch, supplier
):
    payload = receiving_payload(branch, supplier)
    first = inventory_client.post(RECEIVING_URL, payload, format="json")
    assert first.status_code == 201, first.data
    assert first.data["scanned_product"] == str(scan_product.pk)
    assert first.data["scanned_line"]
    grn_id = first.data["id"]
    grn = GoodsReceivedNote.objects.get(pk=grn_id)
    line = grn.lines.get()
    assert grn.purchase_order is None
    assert line.quantity_received == Decimal("10.000")
    assert line.quantity_damaged == Decimal("1.000")
    assert line.quantity_rejected == Decimal("1.000")
    assert line.units_per_pack == Decimal("6.000")
    scan_product.refresh_from_db()
    assert scan_product.stock_level == 0

    replay = inventory_client.post(RECEIVING_URL, payload, format="json")
    assert replay.status_code == 200, replay.data
    assert replay.data["scanned_product"] == str(scan_product.pk)
    assert replay.data["scanned_line"] == first.data["scanned_line"]
    assert ReceiptScanRecord.objects.count() == 1
    assert grn.lines.get().quantity_received == Decimal("10.000")

    second_payload = receiving_payload(
        branch,
        supplier,
        grn=grn_id,
        supplier=None,
        scanned_quantity="1",
        quantity_damaged="0",
        quantity_rejected="0",
        client_key=str(uuid4()),
    )
    second = inventory_client.post(RECEIVING_URL, second_payload, format="json")
    assert second.status_code == 200, second.data
    assert grn.lines.get().quantity_received == Decimal("16.000")
    assert ReceiptScanRecord.objects.count() == 2

    confirmation_key = str(uuid4())
    posted = inventory_client.post(
        CONFIRM_URL, {"grn": grn_id, "client_key": confirmation_key}, format="json"
    )
    assert posted.status_code == 200, posted.data
    assert posted.data["status"] == "POSTED"
    scan_product.refresh_from_db()
    assert scan_product.stock_level == 16
    assert InventoryMovement.objects.filter(reference_id=grn_id).count() == 1

    posted_retry = inventory_client.post(
        CONFIRM_URL, {"grn": grn_id, "client_key": confirmation_key}, format="json"
    )
    assert posted_retry.status_code == 200
    assert posted_retry.data["idempotent"] is True
    scan_product.refresh_from_db()
    assert scan_product.stock_level == 16
    assert InventoryMovement.objects.filter(reference_id=grn_id).count() == 1


def test_receiving_unknown_product_returns_prefill_not_stock(inventory_client, branch, supplier):
    response = inventory_client.post(
        RECEIVING_URL,
        receiving_payload(branch, supplier, barcode="036000291452", barcode_format="UPC_A"),
        format="json",
    )
    assert response.status_code == 404
    assert response.data["status"] == "new_product_required"
    assert response.data["stock_changed"] is False
    assert not GoodsReceivedNote.objects.exists()


def test_shared_catalog_is_opt_in_and_platform_moderated(
    inventory_client, admin_user, platform_admin, organization
):
    admin = APIClient()
    admin.force_authenticate(user=admin_user)
    platform = APIClient()
    platform.force_authenticate(user=platform_admin)
    submit_url = "/api/v2/product-intel/shared/submit/"
    payload = {
        "barcode": "4006381333931",
        "barcode_format": "EAN_13",
        "name": "Shared milk",
        "brand": "Shared brand",
    }
    denied = inventory_client.post(submit_url, payload, format="json")
    assert denied.status_code == 403
    settings_response = admin.patch(
        "/api/v2/product-intel/settings/", {"shared_catalog_opt_in": True}, format="json"
    )
    assert settings_response.status_code == 200, settings_response.data
    submitted = inventory_client.post(submit_url, payload, format="json")
    assert submitted.status_code == 201, submitted.data
    entry = SharedCatalogEntry.objects.get(pk=submitted.data["id"])
    assert entry.status == "PENDING"
    assert (
        inventory_client.patch(
            f"/api/v2/product-intel/shared/{entry.pk}/moderate/",
            {"status": "APPROVED"},
            format="json",
        ).status_code
        == 403
    )
    moderated = platform.patch(
        f"/api/v2/product-intel/shared/{entry.pk}/moderate/", {"status": "APPROVED"}, format="json"
    )
    assert moderated.status_code == 200, moderated.data
    entry.refresh_from_db()
    assert entry.status == "APPROVED"


def test_ai_recognition_is_disabled_and_never_auto_registers(inventory_client):
    response = inventory_client.post(
        "/api/v2/product-intel/recognize/",
        {"image": SimpleUploadedFile("product.jpg", b"image bytes", content_type="image/jpeg")},
        format="multipart",
    )
    assert response.status_code == 503
    assert response.data["manual_registration_available"] is True
    assert Product.objects.count() == 0
