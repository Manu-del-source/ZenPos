import csv
import json
from decimal import Decimal
from io import StringIO

from modules.accounts.models import UserBranchAccess, UserRole
from modules.catalog.models import Product, ProductBarcode, Unit
from modules.core.models import AuditLog
from modules.inventory.models import BranchStock

IMPORT = "/api/v2/products/import-csv/"
EXPORT = "/api/v2/products/export-csv/"
ALERTS = "/api/v2/products/low-stock/"
HEADER = "name,sku,barcode,price,cost_price,unit_abbreviation,low_stock_threshold\n"
RICE = "Rice,RICE-1,000123,120.50,90.25,kg,5\n"


def submit(client, source, dry_run=True):
    return client.post(IMPORT, {"csv": source, "dry_run": dry_run}, format="json")


def test_csv_validate_and_create(manager_client, organization):
    unit = Unit.objects.create(
        organization=organization, name="Kilogram", abbreviation="kg", allows_fraction=True
    )
    response = submit(manager_client, HEADER + RICE)
    assert response.status_code == 200, response.data
    assert response.data == {"dry_run": True, "valid": 1, "created": 0, "errors": []}
    assert not Product.objects.filter(organization=organization).exists()

    response = submit(manager_client, HEADER + RICE, dry_run=False)
    assert response.status_code == 200, response.data
    assert response.data["created"] == 1
    product = Product.objects.get(organization=organization)
    assert product.unit == unit
    assert product.price == Decimal("120.50")
    assert product.stock_level == 0
    assert product.low_stock_threshold == 5
    assert product.barcodes.get(is_primary=True).barcode == "000123"
    assert AuditLog.objects.filter(action="catalog.csv_imported").count() == 1

    # The same file cannot create duplicates on an uncertain network retry.
    replay = submit(manager_client, HEADER + RICE, dry_run=False)
    assert replay.status_code == 400
    assert replay.data["created"] == 0
    assert Product.objects.filter(organization=organization).count() == 1


def test_csv_import_and_export_preserve_weighted_product_fields(manager_client, organization):
    Unit.objects.create(
        organization=organization, name="Kilogram", abbreviation="kg", allows_fraction=True
    )
    header = (
        "name,sku,barcode,price,cost_price,unit_abbreviation,sale_by_weight,weighted_barcode_code\n"
    )
    response = submit(
        manager_client,
        header + "Apples,APPLES,000125,250,100,kg,true,12345\n",
        dry_run=False,
    )
    assert response.status_code == 200, response.data
    product = Product.objects.get(organization=organization)
    assert product.sale_by_weight is True
    assert product.weighted_barcode_code == "12345"

    exported = manager_client.get(EXPORT)
    rows = list(csv.DictReader(StringIO(b"".join(exported.streaming_content).decode())))
    assert rows[0]["sale_by_weight"] == "true"
    assert rows[0]["weighted_barcode_code"] == "12345"


def test_csv_invalid_rows_are_atomic(manager_client, organization):
    source = HEADER + "Milk,MILK,001,100,70,,3\nBad,BAD,002,0,-2,kg,2\n"
    response = submit(manager_client, source, dry_run=False)
    assert response.status_code == 400
    assert response.data["valid"] == 1
    assert response.data["errors"][0]["row"] == 3
    assert not Product.objects.filter(organization=organization).exists()
    assert not AuditLog.objects.filter(action="catalog.csv_imported").exists()


def test_csv_duplicate_barcodes_and_wrong_headers(manager_client, product_barcode):
    data = "name,barcode,price,cost_price\nMilk,111111,100,80\nBread,222222,50,30\n"
    data += "Bread2,222222,50,30\n"
    response = submit(manager_client, data)
    assert response.status_code == 400
    assert [error["row"] for error in response.data["errors"]] == [2, 4]
    assert submit(manager_client, "name,barcode,price,cost_price,stock_level\n").status_code == 400
    assert submit(manager_client, "name,barcode,barcode,price,cost_price\n").status_code == 400
    assert submit(manager_client, HEADER + "\x00").status_code == 400


def test_csv_is_tenant_scoped_and_export_safe(
    manager_client, organization, other_organization, foreign_product, make_product
):
    ProductBarcode.objects.create(
        organization=other_organization, product=foreign_product, barcode="777", is_primary=True
    )
    result = submit(manager_client, "name,barcode,price,cost_price\n=1+1,777,10,5\n", dry_run=False)
    assert result.status_code == 200, result.data
    archived = make_product(name="Archived")
    archived.soft_delete()
    response = manager_client.get(EXPORT)
    assert response.status_code == 200
    content = b"".join(response.streaming_content).decode()
    rows = list(csv.DictReader(StringIO(content)))
    assert len(rows) == 1
    assert rows[0]["name"] == "'=1+1"
    assert rows[0]["barcode"] == "777"
    assert rows[0]["price"] == "10.00"
    assert foreign_product.name not in content


def test_catalogue_batch_requires_head_office_permissions(
    authenticated_client, manager, branch, platform_admin
):
    assert submit(authenticated_client, HEADER + RICE).status_code == 403
    assert authenticated_client.get(EXPORT).status_code == 403

    UserRole.objects.filter(user=manager).update(branch=branch)
    authenticated_client.force_authenticate(user=manager)
    assert submit(authenticated_client, HEADER + RICE).status_code == 403
    assert authenticated_client.get(EXPORT).status_code == 403

    authenticated_client.force_authenticate(user=platform_admin)
    assert submit(authenticated_client, HEADER + RICE).status_code == 403
    assert authenticated_client.get(EXPORT).status_code == 403


def test_low_stock_uses_branch_balances_not_global_stock(
    manager_client, organization, branch, other_branch, make_product, foreign_product
):
    low = make_product(name="Rice", low_stock_threshold=5, stock_level=400)
    missing = make_product(name="Beans", low_stock_threshold=7, stock_level=80)
    healthy = make_product(name="Oil", low_stock_threshold=3)
    make_product(name="Service", track_inventory=False)
    make_product(name="Disabled", is_active=False)
    archived = make_product(name="Archived")
    archived.soft_delete()
    BranchStock.objects.create(
        organization=organization, branch=branch, product=low, quantity=Decimal("2.500")
    )
    BranchStock.objects.create(
        organization=organization, branch=other_branch, product=low, quantity=Decimal("20")
    )
    BranchStock.objects.create(
        organization=organization, branch=branch, product=healthy, quantity=Decimal("10")
    )
    response = manager_client.get(ALERTS, {"branch": str(branch.pk)})
    assert response.status_code == 200, response.data
    results = {row["id"]: row for row in response.data["results"]}
    assert set(results) == {str(low.pk), str(missing.pk)}
    assert Decimal(results[str(low.pk)]["branch_quantity"]) == Decimal("2.500")
    assert results[str(low.pk)]["has_branch_balance"] is True
    assert results[str(missing.pk)]["has_branch_balance"] is False
    assert str(foreign_product.pk) not in results
    response = manager_client.get(ALERTS, {"branch": str(other_branch.pk)})
    assert str(low.pk) not in {row["id"] for row in response.data["results"]}


def test_low_stock_enforces_branch_and_tenant(
    manager_client, manager, branch, other_branch, foreign_branch
):
    UserBranchAccess.objects.create(user=manager, branch=branch)
    assert manager_client.get(ALERTS, {"branch": str(other_branch.pk)}).status_code == 403
    assert manager_client.get(ALERTS, {"branch": str(foreign_branch.pk)}).status_code == 404
    assert manager_client.get(ALERTS, {"branch": "not-a-uuid"}).status_code == 400
    assert manager_client.get(ALERTS).status_code == 400


def test_legacy_headers_import_book_specifications(manager_client, organization):
    header = (
        "Product Name,Primary Barcode,Selling Price,Cost Price,Product Type,Number of Pages,size\n"
    )
    source = header + "Kasuku 48 pages,00123,60,35,Exercise book,48,A5\n"
    response = submit(manager_client, source, dry_run=False)
    assert response.status_code == 200, response.data
    product = Product.objects.get(organization=organization)
    assert product.product_type == "Exercise book"
    assert product.specifications == {"Pages": "48", "Size": "A5"}
    assert product.barcodes.get(is_primary=True).barcode == "00123"
    assert product.stock_level == 0
    exported = manager_client.get(EXPORT)
    rows = list(csv.DictReader(StringIO(b"".join(exported.streaming_content).decode())))
    assert json.loads(rows[0]["specifications"]) == product.specifications


def test_import_invalid_pages_rejected_without_stock_writes(manager_client, organization):
    response = submit(
        manager_client,
        "name,barcode,price,cost_price,pages\nBook,001,60,35,-48\n",
        dry_run=False,
    )
    assert response.status_code == 400
    assert not Product.objects.filter(organization=organization).exists()


def test_catalogue_generates_sku_and_preserves_it_on_edit(manager_client, organization):
    payload = {
        "name": "Kasuku exercise book",
        "barcode": "00125",
        "price": "60",
        "cost_price": "35",
        "specifications": {"Pages": "48"},
    }
    first = manager_client.post("/api/v2/products/", payload, format="json")
    assert first.status_code == 201, first.data
    assert first.data["sku"] == "KAS-48P-0001"
    second = manager_client.post(
        "/api/v2/products/", {**payload, "barcode": "00126", "sku": ""}, format="json"
    )
    assert second.status_code == 201, second.data
    assert second.data["sku"] == "KAS-48P-0002"
    url = f"/api/v2/products/{first.data['id']}/"
    edited = manager_client.patch(url, {"name": "Renamed book", "sku": ""}, format="json")
    assert edited.status_code == 200, edited.data
    assert edited.data["sku"] == first.data["sku"]
    product = Product.objects.get(pk=first.data["id"], organization=organization)
    assert product.sku_registry_entry.sku == product.sku


def test_import_generates_blanks_but_preserves_existing_codes(manager_client, organization):
    header = "name,barcode,price,cost_price,sku,pages\n"
    source = header + "Book,001,60,35,,48\nBook,002,60,35,BOO-48P-0001,48\n"
    preview = submit(manager_client, source)
    assert preview.status_code == 200, preview.data
    assert not Product.objects.filter(organization=organization).exists()
    created = submit(manager_client, source, dry_run=False)
    assert created.status_code == 200, created.data
    assert set(Product.objects.filter(organization=organization).values_list("sku", flat=True)) == {
        "BOO-48P-0001",
        "BOO-48P-0002",
    }
    legacy = submit(manager_client, header + "Pen,003,40,10,legacy-03,\n", dry_run=False)
    assert legacy.status_code == 200, legacy.data
    assert Product.objects.get(organization=organization, name="Pen").sku == "legacy-03"


def test_import_rejects_duplicate_manual_sku_case_insensitively(manager_client, organization):
    source = (
        "name,barcode,price,cost_price,sku\n"
        "Book,001,60,35,EXISTING-1\n"
        "Pen,002,30,10,existing-1\n"
    )
    for dry_run in (True, False):
        response = submit(manager_client, source, dry_run=dry_run)
        assert response.status_code == 400, response.data
        assert "sku" in response.data["errors"][0]["errors"]
        assert not Product.objects.filter(organization=organization).exists()
